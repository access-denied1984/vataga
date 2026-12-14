"""The write ledger (C10, C11, T10): `vataga/engine/writes/ledger.py`."""
import hashlib
import json
import multiprocessing
import os
import threading

import pytest

from vataga.engine.writes import ledger
from vataga.engine.writes.scopes import Op

REPOSITORY, REFERENCE = "owner/app", "owner/app#1"
GENERATION = (1, "alpha", 2)
NEWER, OLDER = (1, "alpha", 3), (1, "alpha", 1)


def op(id="a", scopes=("issue:1",), generation=GENERATION, digest="d", port="tracker", method="comment"):
    return Op(id, REPOSITORY, port, method, tuple(scopes), generation, digest, {"number": 1})


def admit(state, operation, reference=REFERENCE):
    return ledger.admit(state, operation, reference)


def path(state):
    return state / "writes" / f"{hashlib.sha1(REPOSITORY.encode()).hexdigest()[:16]}.jsonl"


def records(state):
    return [json.loads(line) for line in path(state).read_text().splitlines()]


def kinds(state):
    return [record.get("t") for record in records(state)[1:]]


def add(state, data):
    with path(state).open("ab") as file:
        file.write(data)


def test_a_grant_is_written_after_the_header(tmp_path):
    assert admit(tmp_path, op()) == ledger.Granted("a")
    header, fence, grant = records(tmp_path)
    assert header == {"repository": REPOSITORY}
    assert (fence["t"], fence["reference"], fence["generation"]) == ("fence", REFERENCE, list(GENERATION))
    assert grant["t"] == "grant" and grant["reference"] == REFERENCE and grant["at"]
    assert grant["op"] == {"id": "a", "repository": REPOSITORY, "port": "tracker", "method": "comment",
                           "scopes": ["issue:1"], "generation": list(GENERATION), "digest": "d", "detail": {"number": 1}}


def test_every_appending_call_fsyncs_the_ledger(tmp_path, monkeypatch):
    synced, real = [], os.fsync
    monkeypatch.setattr(os, "fsync", lambda fd: (synced.append(os.fstat(fd).st_ino), real(fd)))
    for call in (lambda: admit(tmp_path, op()), lambda: ledger.settle(tmp_path, REPOSITORY, "a", "done"),
                 lambda: ledger.fence(tmp_path, REPOSITORY, REFERENCE, NEWER)):
        synced.clear()
        call()
        assert path(tmp_path).stat().st_ino in synced


def test_reads_of_a_missing_ledger_create_nothing(tmp_path):
    assert ledger.open_ops(tmp_path, REPOSITORY) == []
    assert ledger.handed_over(tmp_path, REPOSITORY) is None
    assert ledger.settle(tmp_path, REPOSITORY, "a", "done") is False
    assert not path(tmp_path).exists()


def test_a_handed_over_ledger_refuses_everything_first(tmp_path):
    admit(tmp_path, op())
    add(tmp_path, b'{"t": "handed_over", "to": "beta", "at": "now"}\n')
    assert ledger.handed_over(tmp_path, REPOSITORY) == "beta"
    for operation in (op(), op("b"), op("r", port="run")):
        assert admit(tmp_path, operation) == ledger.Refused("writer moved to beta")


def test_a_fence_above_refuses_the_old_generation_and_keeps_its_open_ops_blocking(tmp_path):
    admit(tmp_path, op())
    ledger.fence(tmp_path, REPOSITORY, REFERENCE, NEWER)
    for operation in (op(), op("b", ("issue:2",))):
        assert admit(tmp_path, operation) == ledger.Refused("superseded by (1, 'alpha', 3)")
    assert isinstance(admit(tmp_path, op("c", generation=NEWER)), ledger.Held)
    assert [found.op.id for found in ledger.open_ops(tmp_path, REPOSITORY)] == ["a"]


def test_a_lower_or_equal_fence_is_ignored(tmp_path):
    ledger.fence(tmp_path, REPOSITORY, REFERENCE, NEWER)
    ledger.fence(tmp_path, REPOSITORY, REFERENCE, OLDER)
    ledger.fence(tmp_path, REPOSITORY, REFERENCE, NEWER)
    assert kinds(tmp_path) == ["fence"]
    assert isinstance(admit(tmp_path, op()), ledger.Refused)


def test_a_fence_is_of_its_reference_alone(tmp_path):
    ledger.fence(tmp_path, REPOSITORY, REFERENCE, NEWER)
    assert admit(tmp_path, op(), "owner/app#2") == ledger.Granted("a")
    assert admit(tmp_path, op("b", ("issue:2",), OLDER), None) == ledger.Granted("b")


def test_a_generation_above_the_fence_is_recorded(tmp_path):
    admit(tmp_path, op())
    assert admit(tmp_path, op("b", ("issue:2",), NEWER)) == ledger.Granted("b")
    assert isinstance(admit(tmp_path, op("c", ("issue:3",))), ledger.Refused)


def test_the_same_id_open_or_done_with_another_digest_is_refused(tmp_path):
    admit(tmp_path, op())
    refused = ledger.Refused("operation id reused with other content")
    assert admit(tmp_path, op(digest="other")) == refused
    ledger.settle(tmp_path, REPOSITORY, "a", "done")
    assert admit(tmp_path, op(digest="other")) == refused
    ledger.settle(tmp_path, REPOSITORY, "a", "failed")      # not open: changes nothing
    assert admit(tmp_path, op(digest="other")) == refused


def test_the_same_id_settled_failed_is_granted_with_another_digest_which_is_then_the_recorded_one(tmp_path):
    admit(tmp_path, op())
    ledger.settle(tmp_path, REPOSITORY, "a", "failed")
    assert admit(tmp_path, op(digest="other")) == ledger.Granted("a")
    assert [found.op.digest for found in ledger.open_ops(tmp_path, REPOSITORY)] == ["other"]
    assert admit(tmp_path, op()) == ledger.Refused("operation id reused with other content")
    assert admit(tmp_path, op("b")) == ledger.Held(f"comment of {REFERENCE} (a) is open", ("a",))


def test_a_failed_id_with_another_digest_is_held_by_an_overlapping_open_op(tmp_path):
    admit(tmp_path, op())
    ledger.settle(tmp_path, REPOSITORY, "a", "failed")
    admit(tmp_path, op("b"))
    assert admit(tmp_path, op(digest="other")) == ledger.Held(f"comment of {REFERENCE} (b) is open", ("b",))
    assert kinds(tmp_path).count("grant") == 2


def test_the_same_id_open_is_held_and_not_granted_again(tmp_path):
    admit(tmp_path, op())
    assert admit(tmp_path, op()) == ledger.Held("outcome of a unknown", ("a",))
    assert kinds(tmp_path).count("grant") == 1


def test_the_same_id_settled_done_answers_the_recorded_result(tmp_path):
    admit(tmp_path, op())
    assert ledger.settle(tmp_path, REPOSITORY, "a", "done", {"number": 9}, by="verify") is True
    assert admit(tmp_path, op()) == ledger.Done("a", {"number": 9})
    assert kinds(tmp_path).count("grant") == 1
    settled = records(tmp_path)[-1]
    assert (settled["outcome"], settled["result"], settled["by"]) == ("done", {"number": 9}, "verify")


def test_the_same_id_settled_failed_is_granted_again(tmp_path):
    admit(tmp_path, op())
    ledger.settle(tmp_path, REPOSITORY, "a", "failed")
    assert ledger.open_ops(tmp_path, REPOSITORY) == []
    assert admit(tmp_path, op()) == ledger.Granted("a")
    assert [found.op.id for found in ledger.open_ops(tmp_path, REPOSITORY)] == ["a"]


def test_settle_answers_false_for_an_id_that_is_not_open(tmp_path):
    admit(tmp_path, op())
    assert ledger.settle(tmp_path, REPOSITORY, "nothing", "done") is False
    assert ledger.settle(tmp_path, REPOSITORY, "a", "done") is True
    assert ledger.settle(tmp_path, REPOSITORY, "a", "failed") is False
    assert kinds(tmp_path).count("settle") == 1


@pytest.mark.parametrize("generation", [GENERATION, NEWER])
def test_an_open_op_blocks_an_overlapping_op_of_any_generation(tmp_path, generation):
    admit(tmp_path, op())
    assert admit(tmp_path, op("b", generation=generation)) == ledger.Held(f"comment of {REFERENCE} (a) is open", ("a",))
    assert admit(tmp_path, op("c", ("issue:2",), generation)) == ledger.Granted("c")


def test_every_blocking_op_is_named(tmp_path):
    admit(tmp_path, op("a", ("issue:1",)), None)
    admit(tmp_path, op("b", ("issue:2",)))
    assert admit(tmp_path, op("c", ("repo",))) == ledger.Held("comment of no task (a) is open", ("a", "b"))


def test_a_legacy_op_is_granted_even_when_overlapping_and_holds_like_any_open_one(tmp_path):
    admit(tmp_path, op())
    assert admit(tmp_path, op("r", port="run", method="push")) == ledger.Granted("r")
    assert admit(tmp_path, op("r", port="run", method="push")) == ledger.Granted("r")
    assert kinds(tmp_path)[-1] == "legacy"
    assert admit(tmp_path, op("b")).blocking == ("a", "r")
    assert [(found.op.id, found.legacy) for found in ledger.open_ops(tmp_path, REPOSITORY)] == [("a", False), ("r", True)]
    assert ledger.settle(tmp_path, REPOSITORY, "r", "done") is True


def test_a_legacy_op_skips_the_fence(tmp_path):
    ledger.fence(tmp_path, REPOSITORY, REFERENCE, NEWER)
    assert admit(tmp_path, op("r", port="run")) == ledger.Granted("r")


def test_open_ops_gives_the_op_its_reference_and_time(tmp_path):
    admit(tmp_path, op())
    found, = ledger.open_ops(tmp_path, REPOSITORY)
    assert found == ledger.OpenOp(op(), REFERENCE, records(tmp_path)[-1]["at"], False)


@pytest.mark.parametrize("line", [b"not json\n", b'{"t": "unknown"}\n', b'{"t": "grant"}\n', b"[1]\n", b"\xff\n"])
def test_a_corrupt_middle_line_holds_every_admit(tmp_path, line):
    admit(tmp_path, op())
    add(tmp_path, line)
    add(tmp_path, b'{"t": "settle", "id": "a", "outcome": "done", "result": null, "by": "call", "at": "now"}\n')
    before = path(tmp_path).read_bytes()
    for operation in (op(), op("b", ("issue:2",)), op("r", port="run")):
        assert admit(tmp_path, operation) == ledger.Held("ledger unreadable", ())
    for call in (lambda: ledger.settle(tmp_path, REPOSITORY, "a", "done"),
                 lambda: ledger.fence(tmp_path, REPOSITORY, REFERENCE, NEWER),
                 lambda: ledger.open_ops(tmp_path, REPOSITORY), lambda: ledger.handed_over(tmp_path, REPOSITORY)):
        with pytest.raises(ledger.LedgerError):
            call()
    assert path(tmp_path).read_bytes() == before


@pytest.mark.parametrize("torn", [b'{"t": "settle", "id": "a"', b'{"t": "settle", "id": "a", "outcome": "done"}', b"\xd0"])
def test_a_torn_last_line_is_ignored_and_dropped_by_the_next_append(tmp_path, torn):
    admit(tmp_path, op())
    add(tmp_path, torn)
    assert [found.op.id for found in ledger.open_ops(tmp_path, REPOSITORY)] == ["a"]
    assert admit(tmp_path, op("b", ("issue:2",))) == ledger.Granted("b")
    assert kinds(tmp_path) == ["fence", "grant", "grant"]


def test_a_torn_header_is_written_again(tmp_path):
    path(tmp_path).parent.mkdir()
    path(tmp_path).write_bytes(b'{"reposi')
    assert admit(tmp_path, op()) == ledger.Granted("a")
    assert records(tmp_path)[0] == {"repository": REPOSITORY}


def _crash_after_grant(state):
    admit(state, op())
    os._exit(0)


def test_an_op_stays_open_when_the_process_dies_between_grant_and_settle(tmp_path):
    process = multiprocessing.get_context("forkserver").Process(target=_crash_after_grant, args=(tmp_path,))
    process.start()
    process.join(30)
    assert process.exitcode == 0
    assert admit(tmp_path, op()) == ledger.Held("outcome of a unknown", ("a",))


def _race(state, id, barrier, answers):
    barrier.wait(30)
    answers.put(type(admit(state, op(id))).__name__)


def test_two_processes_admitting_overlapping_ops_get_one_grant(tmp_path):
    context = multiprocessing.get_context("forkserver")
    for attempt in range(10):
        state, barrier, answers = tmp_path / str(attempt), context.Barrier(2), context.Queue()
        processes = [context.Process(target=_race, args=(state, id, barrier, answers)) for id in ("a", "b")]
        for process in processes:
            process.start()
        found = sorted(answers.get(timeout=30) for _ in processes)
        for process in processes:
            process.join(30)
        assert found == ["Granted", "Held"]


def test_admit_waits_for_the_lock_of_the_file(tmp_path):
    import fcntl
    admit(tmp_path, op())
    answers = []
    thread = threading.Thread(target=lambda: answers.append(admit(tmp_path, op("b", ("issue:2",)))))
    with path(tmp_path).open("rb") as file:
        fcntl.flock(file, fcntl.LOCK_EX)
        thread.start()
        thread.join(0.2)
        assert thread.is_alive() and not answers
    thread.join(30)
    assert answers == [ledger.Granted("b")]
