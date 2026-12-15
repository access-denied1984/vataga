"""Durable repository-wide writer holds (W8): `vataga/engine/writes/ledger.py`."""
import fcntl
import json
import multiprocessing
import os
import threading

import pytest

from tests.engine.test_write_ledger import GENERATION, REFERENCE, REPOSITORY, add, admit, kinds, op, path, records
from vataga.engine.fleet import runner as runner_
from vataga.engine.writes import ledger

HOLD = dict(incident="loss-1", runner="beta", epoch="e1")


def hold(state, **changes):
    return ledger.hold(state, REPOSITORY, **{**HOLD, **changes})


def test_a_hold_is_acknowledged_after_it_is_on_disk(tmp_path, monkeypatch):
    synced, real = [], os.fsync
    monkeypatch.setattr(os, "fsync", lambda fd: (synced.append(os.fstat(fd).st_ino), real(fd)))
    ack = hold(tmp_path)
    assert (ack.status, ack.incident, ack.runner, ack.epoch, ack.open) == ("held", "loss-1", "beta", "e1", ())
    assert path(tmp_path).stat().st_ino in synced
    assert kinds(tmp_path) == ["hold"]
    assert ledger.holds(tmp_path, REPOSITORY) == [ack]


def test_a_hold_makes_no_operation_up(tmp_path):
    hold(tmp_path)
    assert ledger.open_ops(tmp_path, REPOSITORY) == []
    assert "legacy" not in kinds(tmp_path) and "grant" not in kinds(tmp_path)


def test_a_hold_is_idempotent_and_keeps_its_first_acknowledgement(tmp_path):
    admit(tmp_path, op())
    first = hold(tmp_path)
    ledger.settle(tmp_path, REPOSITORY, "a", "done")
    again = hold(tmp_path)
    assert again == ledger.HoldAck(**{**first.__dict__, "status": "already"})
    assert again.open == ("a",)
    assert kinds(tmp_path).count("hold") == 1


def test_holds_of_other_incidents_runners_or_epochs_are_separate(tmp_path):
    hold(tmp_path)
    for other in ({"incident": "loss-2"}, {"runner": "gamma"}, {"epoch": "e2"}):
        assert hold(tmp_path, **other).status == "held"
    assert len(ledger.holds(tmp_path, REPOSITORY)) == 4


def test_admissions_before_a_hold_are_granted_and_after_it_held(tmp_path):
    assert admit(tmp_path, op("a")) == ledger.Granted("a")
    hold(tmp_path)
    ledger.settle(tmp_path, REPOSITORY, "a", "done")
    for operation, reference in ((op("b", ("issue:2",)), REFERENCE), (op("c", ("issue:3",)), None),
                                 (op("r", port="run"), REFERENCE)):
        answer = admit(tmp_path, operation, reference)
        assert isinstance(answer, ledger.Held) and "loss-1" in answer.reason
    assert [found.op.id for found in ledger.open_ops(tmp_path, REPOSITORY)] == []
    assert "legacy" not in kinds(tmp_path)


def test_grants_already_made_are_accounted_for_and_still_settle(tmp_path):
    admit(tmp_path, op("a"))
    admit(tmp_path, op("b", ("issue:2",)))
    ack = hold(tmp_path)
    assert ack.open == ("a", "b")
    assert ledger.settle(tmp_path, REPOSITORY, "a", "done", {"x": 1}) is True
    assert ledger.settle(tmp_path, REPOSITORY, "b", "failed") is True
    assert ledger.holds(tmp_path, REPOSITORY) == [ack]        # settlement releases nothing


def test_a_settled_operation_is_still_answered_from_its_result_under_a_hold(tmp_path):
    admit(tmp_path, op("a"))
    ledger.settle(tmp_path, REPOSITORY, "a", "done", {"x": 1})
    hold(tmp_path)
    assert admit(tmp_path, op("a")) == ledger.Done("a", {"x": 1})


def test_a_hold_survives_a_restart_and_a_torn_tail(tmp_path):
    ack = hold(tmp_path)
    add(tmp_path, b'{"t": "gra')
    assert ledger.holds(tmp_path, REPOSITORY) == [ack]
    assert isinstance(admit(tmp_path, op()), ledger.Held)
    assert hold(tmp_path).status == "already"


def test_a_hold_is_released_only_by_the_reconciliation_and_once(tmp_path):
    hold(tmp_path)
    assert ledger.release_hold(tmp_path, REPOSITORY, "loss-1", "beta", "e2") is False
    assert isinstance(admit(tmp_path, op()), ledger.Held)
    assert ledger.release_hold(tmp_path, REPOSITORY, "loss-1", "beta", "e1") is True
    assert ledger.release_hold(tmp_path, REPOSITORY, "loss-1", "beta", "e1") is False
    assert admit(tmp_path, op()) == ledger.Granted("a")
    assert ledger.holds(tmp_path, REPOSITORY) == []


def test_one_released_hold_leaves_the_others_holding(tmp_path):
    hold(tmp_path)
    hold(tmp_path, incident="loss-2")
    ledger.release_hold(tmp_path, REPOSITORY, "loss-1", "beta", "e1")
    answer = admit(tmp_path, op())
    assert isinstance(answer, ledger.Held) and "loss-2" in answer.reason


def test_a_released_hold_can_be_installed_again(tmp_path):
    hold(tmp_path)
    ledger.release_hold(tmp_path, REPOSITORY, "loss-1", "beta", "e1")
    assert hold(tmp_path).status == "held"
    assert isinstance(admit(tmp_path, op()), ledger.Held)


def test_a_hold_on_a_handed_over_ledger_survives_the_take_over(tmp_path):
    hold(tmp_path)
    assert ledger.hand_over(tmp_path, REPOSITORY, "gamma") == "handed"
    assert admit(tmp_path, op()) == ledger.Refused("writer moved to gamma")
    ledger.take_over(tmp_path, REPOSITORY)
    assert isinstance(admit(tmp_path, op()), ledger.Held)


@pytest.mark.parametrize("bad", [dict(incident=""), dict(runner=""), dict(epoch=""), dict(incident=1), dict(epoch=None)])
def test_a_hold_without_a_stable_key_is_refused(tmp_path, bad):
    with pytest.raises(ValueError):
        hold(tmp_path, **bad)
    assert not path(tmp_path).exists()


def test_an_unreadable_ledger_is_not_held_over_but_raises_for_a_hold(tmp_path):
    hold(tmp_path)
    add(tmp_path, b"nonsense\n")
    with pytest.raises(ledger.LedgerError):
        hold(tmp_path, incident="loss-2")
    assert admit(tmp_path, op()) == ledger.Held("ledger unreadable", ())


def test_a_failed_append_acknowledges_nothing_and_holds_nothing(tmp_path, monkeypatch):
    admit(tmp_path, op("seed"))
    ledger.settle(tmp_path, REPOSITORY, "seed", "done")

    def broken(fd):
        raise OSError("disk")
    with monkeypatch.context() as patched:
        patched.setattr(os, "fsync", broken)
        with pytest.raises(OSError):
            hold(tmp_path)
    # the line may be on disk without an acknowledgement: asking again acknowledges it, once
    assert hold(tmp_path).status in ("held", "already")
    assert kinds(tmp_path).count("hold") == 1
    assert isinstance(admit(tmp_path, op("b", ("issue:2",))), ledger.Held)


def test_a_hold_record_carries_only_its_key_and_the_open_ids(tmp_path):
    admit(tmp_path, op("a"))
    hold(tmp_path)
    record = records(tmp_path)[-1]
    assert set(record) == {"t", "incident", "runner", "epoch", "open", "at"}
    assert record["open"] == ["a"]


def test_a_hold_waits_for_the_lock_and_an_admission_before_it_is_accounted(tmp_path):
    admit(tmp_path, op("a"))
    answers = []
    thread = threading.Thread(target=lambda: answers.append(admit(tmp_path, op("b", ("issue:2",)))))
    with path(tmp_path).open("rb") as file:
        fcntl.flock(file, fcntl.LOCK_EX)
        thread.start()
        thread.join(0.2)
        assert thread.is_alive()
    thread.join(30)
    assert answers == [ledger.Granted("b")]
    assert hold(tmp_path).open == ("a", "b")


def _admit(state, id, barrier, answers):
    barrier.wait(30)
    answers.put(("admit", id, type(admit(state, op(id, (f"issue:{id}",)))).__name__))


def _hold(state, barrier, answers):
    barrier.wait(30)
    answers.put(("hold", "", hold(state).open))


def test_a_hold_racing_admissions_is_serialized_with_every_one_of_them(tmp_path):
    context = multiprocessing.get_context("forkserver")
    for attempt in range(8):
        state, barrier, answers = tmp_path / str(attempt), context.Barrier(4), context.Queue()
        processes = [context.Process(target=_admit, args=(state, id, barrier, answers)) for id in ("1", "2", "3")]
        processes.append(context.Process(target=_hold, args=(state, barrier, answers)))
        for process in processes:
            process.start()
        found = [answers.get(timeout=60) for _ in processes]
        for process in processes:
            process.join(30)
        accounted = next(row[2] for row in found if row[0] == "hold")
        granted = sorted(row[1] for row in found if row[0] == "admit" and row[2] == "Granted")
        assert sorted(accounted) == granted          # every grant is before the hold's ack and none is after
        assert all(row[2] in ("Granted", "Held") for row in found if row[0] == "admit")


def test_the_writer_command_acknowledges_a_hold_and_repeats_it(tmp_path):
    daemon = type("D", (), {"fleet": type("F", (), {"state": tmp_path, "name": "alpha"})()})()
    args = {"repository": REPOSITORY, **HOLD}
    admit(tmp_path, op("a"))
    first = runner_.handle_hold(daemon, args)
    again = runner_.handle_hold(daemon, args)
    assert first == ("ok", {"status": 200, "body": {"result": "held", "open": ["a"], "incident": "loss-1", "runner": "beta", "epoch": "e1", "writer": "alpha"}})
    assert again[1]["body"]["result"] == "already" and again[1]["body"]["open"] == ["a"]
    assert isinstance(admit(tmp_path, op("b", ("issue:2",))), ledger.Held)


@pytest.mark.parametrize("bad", [{}, {"repository": REPOSITORY, "incident": "i", "runner": "r"},
                                 {"repository": REPOSITORY, "incident": "i", "runner": "r", "epoch": 3},
                                 {"repository": 1, "incident": "i", "runner": "r", "epoch": "e"}])
def test_the_writer_command_refuses_what_has_no_key(tmp_path, bad):
    daemon = type("D", (), {"fleet": type("F", (), {"state": tmp_path, "name": "alpha"})()})()
    assert runner_.handle_hold(daemon, bad)[0] == "refused"
    assert not path(tmp_path).exists()


def test_the_command_is_registered(tmp_path):
    assert runner_.HANDLERS["hold"] is runner_.handle_hold


def test_a_legacy_write_begins_only_when_granted_and_is_recorded_then(tmp_path):
    hold(tmp_path)
    assert isinstance(admit(tmp_path, op("r", port="run"), REFERENCE), ledger.Held)
    assert "legacy" not in kinds(tmp_path)
    assert ledger.release_hold(tmp_path, REPOSITORY, **HOLD) is True
    assert admit(tmp_path, op("r", port="run"), REFERENCE) == ledger.Granted("r")
    assert "legacy" in kinds(tmp_path)


def test_the_hold_named_is_the_first_installed(tmp_path):
    hold(tmp_path, incident="loss-9")
    hold(tmp_path, incident="loss-1")
    assert "loss-9" in admit(tmp_path, op()).reason
