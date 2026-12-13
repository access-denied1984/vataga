"""The claims store of authenticated runner reports (C1-C3): `vataga/engine/fleet/claims.py`."""
import json
import multiprocessing
import threading

import pytest

from tests.engine.test_daemon import REPOSITORY, Machine
from vataga.engine import refs
from vataga.engine.fleet import begun, channel, claims, replica, store
from vataga.engine.journal import Journal

A, B, C = "a" * 32, "b" * 32, "c" * 32
ONE, TWO = "owner/app#1", "owner/app#2"


def body(epoch=A, seq=1, offsets=None):
    return {"runner_epoch": epoch, "poll_seq": seq, "begun_offsets": {ONE: 5} if offsets is None else offsets}


def report(epoch=A, seq=1, offsets=None):
    return claims.parse(body(epoch, seq, offsets))


def legacy(*references):
    return claims.Legacy(frozenset(references))


def join(state, name="beta", sha="sha-1"):
    store.save_machine(state, store.Machine(name, sha, "t", None))


def register(state, given, name="beta", sha="sha-1"):
    with claims.admission(state):
        return claims.register(state, name, sha, given)


def stored(state):
    return (state / "fleet" / "claims.json").read_bytes()


def test_parse_sequenced_sorts_begun():
    given = body(offsets={TWO: 0, ONE: 7})
    given["begun"] = "ignored in a sequenced report"
    assert claims.parse(given) == claims.Report(A, 1, ((ONE, 7), (TWO, 0)))


def test_parse_all_absent_is_legacy():
    assert claims.parse({"begun": [ONE, TWO], "machine": "beta"}) == legacy(ONE, TWO)
    assert claims.parse({}) == legacy()


@pytest.mark.parametrize("change, field", [
    ({"poll_seq": True}, "poll_seq"),
    ({"poll_seq": 0}, "poll_seq"),
    ({"poll_seq": -1}, "poll_seq"),
    ({"poll_seq": 1.0}, "poll_seq"),
    ({"poll_seq": None}, "poll_seq"),
    ({"begun_offsets": {ONE: True}}, "begun_offsets"),
    ({"begun_offsets": {ONE: -1}}, "begun_offsets"),
    ({"begun_offsets": {"no-number": 1}}, "begun_offsets"),
    ({"begun_offsets": {"owner/app #1": 1}}, "begun_offsets"),
    ({"begun_offsets": {"owner/app#1\n": 1}}, "begun_offsets"),
    ({"begun_offsets": [ONE]}, "begun_offsets"),
    ({"runner_epoch": "g" * 32}, "runner_epoch"),
    ({"runner_epoch": "A" * 32}, "runner_epoch"),
    ({"runner_epoch": "a" * 31}, "runner_epoch"),
    ({"runner_epoch": A + "\n"}, "runner_epoch"),
    ({"runner_epoch": 1}, "runner_epoch"),
])
def test_parse_refuses_invalid_field(change, field):
    with pytest.raises(claims.InvalidClaims) as error:
        claims.parse({**body(), **change})
    assert str(error.value) == field
    assert isinstance(error.value, ValueError)


@pytest.mark.parametrize("missing", ["runner_epoch", "poll_seq", "begun_offsets"])
def test_parse_refuses_two_of_three(missing):
    given = body()
    del given[missing]
    with pytest.raises(claims.InvalidClaims, match=missing):
        claims.parse(given)


@pytest.mark.parametrize("begun", [None, ONE, {ONE: 1}, ["no-number"], [1], [[ONE]]])
def test_parse_refuses_invalid_legacy_begun(begun):
    with pytest.raises(claims.InvalidClaims, match="^begun$"):
        claims.parse({"begun": begun})


def test_register_new_replay_stale(tmp_path):
    join(tmp_path)
    assert register(tmp_path, report(seq=2)) == "new"
    before = stored(tmp_path)
    assert register(tmp_path, report(seq=2, offsets={TWO: 1})) == "replay"
    assert register(tmp_path, report(seq=1, offsets={TWO: 1})) == "stale"
    assert stored(tmp_path) == before
    assert register(tmp_path, report(seq=3, offsets={TWO: 1})) == "new"
    assert claims.recorded(tmp_path, "beta") == claims.Recorded(A, 3, ((TWO, 1),), frozenset(), "sha-1")
    assert claims.holders(tmp_path, ONE) == {}
    assert claims.holders(tmp_path, TWO) == {"beta": 1}


def test_empty_store_reads(tmp_path):
    assert claims.holders(tmp_path, ONE) == {}
    assert claims.recorded(tmp_path, "beta") is None
    assert claims.current_epoch(tmp_path, "beta") is None


@pytest.mark.parametrize("sha", ["other", None])
def test_register_revoked_writes_nothing(tmp_path, sha):
    if sha:
        join(tmp_path, sha=sha)
    assert register(tmp_path, report()) == "revoked"
    assert register(tmp_path, legacy(ONE)) == "revoked"
    assert not (tmp_path / "fleet" / "claims.json").exists()


def test_epoch_change_answers_new_epoch(tmp_path):
    join(tmp_path)
    assert register(tmp_path, report(A, 3)) == "new"
    assert register(tmp_path, report(B, 1)) == "new epoch"
    assert claims.current_epoch(tmp_path, "beta") == B
    assert register(tmp_path, report(A, 9)) == "stale"
    assert claims.current_epoch(tmp_path, "beta") == B
    assert register(tmp_path, report(C, 1)) == "new epoch"
    assert register(tmp_path, report(B, 9)) == "stale"


def test_legacy_never_clears_sequenced_begun(tmp_path):
    join(tmp_path)
    register(tmp_path, report(seq=4))
    assert register(tmp_path, legacy(ONE, TWO)) == "new"
    assert claims.recorded(tmp_path, "beta") == claims.Recorded(A, 4, ((ONE, 5),), frozenset({ONE, TWO}), "sha-1")
    assert claims.holders(tmp_path, ONE) == {"beta": 5}
    assert claims.holders(tmp_path, TWO) == {"beta": None}
    register(tmp_path, legacy())
    assert claims.holders(tmp_path, ONE) == {"beta": 5}
    assert claims.holders(tmp_path, TWO) == {}
    register(tmp_path, legacy(TWO))
    assert register(tmp_path, report(seq=5)) == "new"
    assert claims.holders(tmp_path, TWO) == {}


def test_legacy_only_record(tmp_path):
    join(tmp_path)
    assert register(tmp_path, legacy(ONE)) == "new"
    assert claims.recorded(tmp_path, "beta") == claims.Recorded(None, 0, (), frozenset({ONE}), "sha-1")
    assert register(tmp_path, report()) == "new"


def test_rejoin_keeps_old_record_as_revoked(tmp_path):
    join(tmp_path)
    register(tmp_path, report(A, 8))
    join(tmp_path, sha="sha-2")
    assert register(tmp_path, report(B, 1, {TWO: 2}), sha="sha-2") == "new epoch"
    assert claims.holders(tmp_path, ONE) == {"beta (revoked)": 5}
    assert claims.holders(tmp_path, TWO) == {"beta": 2}
    assert claims.recorded(tmp_path, "beta").token_sha256 == "sha-2"
    assert register(tmp_path, report(A, 9), sha="sha-2") == "stale"


def test_rejoin_with_same_epoch_starts_a_fresh_record(tmp_path):
    join(tmp_path)
    register(tmp_path, report(A, 8))
    join(tmp_path, sha="sha-2")
    assert register(tmp_path, report(A, 1, {TWO: 2}), sha="sha-2") == "new"
    assert claims.holders(tmp_path, ONE) == {"beta (revoked)": 5}


def test_retired_records_of_one_name_report_the_strictest(tmp_path):
    join(tmp_path)
    register(tmp_path, report(A, 1, {ONE: 9, TWO: 1}))
    join(tmp_path, sha="sha-2")
    register(tmp_path, report(A, 1, {ONE: 3}), sha="sha-2")
    register(tmp_path, legacy(TWO), sha="sha-2")
    join(tmp_path, sha="sha-3")
    register(tmp_path, legacy(), sha="sha-3")
    assert claims.holders(tmp_path, ONE) == {"beta (revoked)": 9}
    assert claims.holders(tmp_path, TWO) == {"beta (revoked)": None}


def test_release_drops_one_holder(tmp_path):
    join(tmp_path)
    join(tmp_path, "gamma")
    register(tmp_path, report(A, 1, {ONE: 5, TWO: 6}))
    register(tmp_path, legacy(ONE), name="gamma")
    join(tmp_path, sha="sha-2")
    register(tmp_path, report(A, 1, {ONE: 7}), sha="sha-2")
    claims.release(tmp_path, ONE, "beta (revoked)")
    assert claims.holders(tmp_path, ONE) == {"beta": 7, "gamma": None}
    assert claims.holders(tmp_path, TWO) == {"beta (revoked)": 6}
    claims.release(tmp_path, ONE, "gamma")
    claims.release(tmp_path, ONE, "beta")
    claims.release(tmp_path, ONE, "nobody")
    assert claims.holders(tmp_path, ONE) == {}


@pytest.mark.parametrize("content", [
    b"{", b"\xff", b"[]", b'{"version": 2}',
    b'{"version": 1}',
    b'{"version": 1, "machines": {"beta": {}}, "retired_records": [], "epochs": {}}',
])
def test_bad_file_raises(tmp_path, content):
    join(tmp_path)
    (tmp_path / "fleet" / "claims.json").write_bytes(content)
    with pytest.raises(claims.ClaimStoreError):
        register(tmp_path, report())
    with pytest.raises(claims.ClaimStoreError):
        claims.holders(tmp_path, ONE)
    assert stored(tmp_path) == content


@pytest.mark.parametrize("field, value", [("seq", None), ("retired", None), ("retired", [1]), ("at", None)])
def test_record_of_another_shape_raises(tmp_path, field, value):
    join(tmp_path)
    register(tmp_path, report())
    data = json.loads(stored(tmp_path))
    data["machines"]["beta"][field] = value
    (tmp_path / "fleet" / "claims.json").write_text(json.dumps(data))
    with pytest.raises(claims.ClaimStoreError):
        register(tmp_path, report(seq=2))


def test_written_file_has_the_c2_shape(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "now_text", lambda: "2030-01-02T03:04:05+00:00")
    join(tmp_path)
    register(tmp_path, report(A, 3))
    register(tmp_path, report(B, 1))
    join(tmp_path, sha="sha-2")
    register(tmp_path, report(C, 2, {TWO: 4}), sha="sha-2")
    assert json.loads(stored(tmp_path)) == {
        "version": 1,
        "machines": {"beta": {"token_sha256": "sha-2", "epoch": C, "retired": [A, B], "seq": 2, "begun": {TWO: 4},
                              "legacy": [], "at": "2030-01-02T03:04:05+00:00"}},
        "retired_records": [{"machine": "beta", "token_sha256": "sha-1", "begun": {ONE: 5}, "legacy": []}],
    }


def test_retired_keeps_the_last_16_epochs(tmp_path):
    join(tmp_path)
    epochs = [f"{number:032x}" for number in range(19)]
    for epoch in epochs:
        register(tmp_path, report(epoch))
    assert json.loads(stored(tmp_path))["machines"]["beta"]["retired"] == epochs[2:18]
    assert register(tmp_path, report(epochs[2], 9)) == "stale"


def test_legacy_report_after_rejoin_keeps_the_epoch_history(tmp_path):
    join(tmp_path)
    register(tmp_path, report(A, 1))
    register(tmp_path, report(B, 8))
    join(tmp_path, sha="sha-2")
    assert register(tmp_path, legacy(TWO), sha="sha-2") == "new"
    assert register(tmp_path, report(A, 9), sha="sha-2") == "stale"
    assert register(tmp_path, report(B, 1), sha="sha-2") == "new"
    assert register(tmp_path, report(C, 1), sha="sha-2") == "new epoch"
    assert register(tmp_path, report(B, 9), sha="sha-2") == "stale"


def test_unreadable_file_raises(tmp_path):
    join(tmp_path)
    (tmp_path / "fleet" / "claims.json").mkdir()
    with pytest.raises(claims.ClaimStoreError):
        register(tmp_path, report())
    with pytest.raises(claims.ClaimStoreError):
        claims.holders(tmp_path, ONE)


def test_failed_write_raises_and_keeps_the_old_file(tmp_path, monkeypatch):
    join(tmp_path)
    register(tmp_path, report(seq=1))
    before = stored(tmp_path)

    def crash(*args):
        raise OSError("crash")

    monkeypatch.setattr("os.replace", crash)
    with pytest.raises(claims.ClaimStoreError):
        register(tmp_path, report(seq=2))
    monkeypatch.undo()
    assert stored(tmp_path) == before
    assert json.loads(before)["version"] == 1


def claim(state, name, barrier):
    barrier.wait(timeout=30)
    with claims.admission(state):
        claims.register(state, name, "sha-1", report())


def test_two_processes_keep_both_machines(tmp_path):
    names = [f"m{number}" for number in range(8)]
    for name in names:
        join(tmp_path, name)
    context = multiprocessing.get_context("fork")
    barrier = context.Barrier(len(names))
    workers = [context.Process(target=claim, args=(tmp_path, name, barrier)) for name in names]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(timeout=30)
    assert [worker.exitcode for worker in workers] == [0] * len(names)
    assert claims.holders(tmp_path, ONE) == {name: 5 for name in names}


def second_thread(lock):
    entered = threading.Event()

    def enter():
        with lock():
            entered.set()

    thread = threading.Thread(target=enter, daemon=True)
    thread.start()
    return thread, entered


def test_admission_reenters_in_one_thread(tmp_path):
    with claims.admission(tmp_path):
        with claims.admission(tmp_path):
            pass
        thread, entered = second_thread(lambda: claims.admission(tmp_path))
        assert not entered.wait(0.3)      # the inner exit did not unlock
    assert entered.wait(10)
    thread.join(10)


def test_admission_is_released_after_an_error(tmp_path):
    with pytest.raises(RuntimeError):
        with claims.admission(tmp_path):
            raise RuntimeError
    thread, entered = second_thread(lambda: claims.admission(tmp_path))
    assert entered.wait(10)


def test_poll_lock_is_per_machine(tmp_path):
    with claims.poll_lock(tmp_path, "beta"):
        assert (tmp_path / "fleet" / "poll" / "beta.lock").is_file()
        _, other = second_thread(lambda: claims.poll_lock(tmp_path, "gamma"))
        assert other.wait(10)
        thread, same = second_thread(lambda: claims.poll_lock(tmp_path, "beta"))
        assert not same.wait(0.3)
    assert same.wait(10)
    thread.join(10)


def test_first_empty_legacy_report_is_recorded(tmp_path):
    join(tmp_path)
    assert register(tmp_path, legacy()) == "new"
    assert claims.recorded(tmp_path, "beta") == claims.Recorded(None, 0, (), frozenset(), "sha-1")


# proven against the replica (C5, C6)

REF = f"{REPOSITORY}#1"
BEGUN = '{"workflow":"task"}\n{"step":"worker","text":"привет"}\n'.encode()
ENDED = b'{"step":"merge","result":"ok"}\n{"ended":"done"}\n{"step":"cleanup","result":"ok"}\n'


@pytest.fixture
def daemon(tmp_path, monkeypatch):
    """A machine's daemon that serves REPOSITORY; the hub's state the tests write is elsewhere under tmp_path."""
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    (tmp_path / "machine").mkdir()
    return Machine(tmp_path / "machine").daemon()


def replicate(state, data, reference=REF, machine="beta"):
    repository, name = reference.rsplit("#", 1)
    path = Journal(repository, name, replica.root_of(state, machine)).path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def engine_and_ref(daemon):
    engine = daemon.engine(REPOSITORY)
    return engine, refs.parse(engine.loaded, REF)


def test_begun_end_is_the_end_of_the_complete_lines(daemon):
    engine, ref = engine_and_ref(daemon)
    assert begun.begun_end(engine, ref, BEGUN + b'{"partial":"\xd0') == len(BEGUN)


@pytest.mark.parametrize("data", [b"", b'{"step":"worker"}', b'{"workflow":"task"}\n', BEGUN + ENDED])
def test_begun_end_is_none_without_an_open_begun_round(daemon, data):
    engine, ref = engine_and_ref(daemon)
    assert begun.begun_end(engine, ref, data) is None


def test_begun_end_refuses_a_line_that_is_no_entry(daemon):
    engine, ref = engine_and_ref(daemon)
    with pytest.raises(ValueError):
        begun.begun_end(engine, ref, b"[1]\n")


@pytest.mark.parametrize("data, offset, expected", [
    (BEGUN, len(BEGUN), "begun"),
    (BEGUN + b'{"partial', len(BEGUN), "begun"),
    (BEGUN + b'{"step":"worker"}\n', len(BEGUN), "begun"),
    (BEGUN + ENDED + b'{"started":"worker"}\n', len(BEGUN), "begun"),
    (BEGUN + ENDED, len(BEGUN), "terminal"),
    (b'{"workflow":"task"}\n', 20, "terminal"),
    (BEGUN, len(BEGUN) + 1, "incomplete"),
    (BEGUN, len(BEGUN) - 1, "incomplete"),
    (BEGUN, 0, "incomplete"),
    (BEGUN, -1, "incomplete"),
    (b"not json\n", 9, "incomplete"),
])
def test_begun_state_over_the_replica(daemon, tmp_path, data, offset, expected):
    replicate(tmp_path / "hub", data)
    assert claims.begun_state(daemon, tmp_path / "hub", "beta", REF, offset) == expected


def test_begun_state_without_a_replica_is_incomplete(daemon, tmp_path):
    replicate(tmp_path / "hub", BEGUN, machine="gamma")
    assert claims.begun_state(daemon, tmp_path / "hub", "beta", REF, len(BEGUN)) == "incomplete"


@pytest.mark.parametrize("reference", ["other/app#1", f"{REPOSITORY}#0", f"{REPOSITORY}#nope-x", "no-number"])
def test_begun_state_of_an_unknown_reference_is_invalid(daemon, tmp_path, reference):
    assert claims.begun_state(daemon, tmp_path / "hub", "beta", reference, 1) == "invalid"


def test_begun_state_without_an_engine_is_invalid(daemon, tmp_path, monkeypatch):
    monkeypatch.setattr(daemon, "engine", lambda repository: None)
    replicate(tmp_path / "hub", BEGUN)
    assert claims.begun_state(daemon, tmp_path / "hub", "beta", REF, len(BEGUN)) == "invalid"


def test_snapshot_of_no_record_is_none(daemon, tmp_path):
    assert channel.claims(daemon, tmp_path / "hub", "beta") is None


def test_snapshot_of_an_empty_record_is_empty(daemon, tmp_path):
    state = tmp_path / "hub"
    join(state)
    register(state, report(offsets={}))
    assert channel.claims(daemon, state, "beta") == claims.ClaimSnapshot(A, 1, (), frozenset(), frozenset(), frozenset())


def test_snapshot_proves_only_what_the_replica_shows(daemon, tmp_path):
    state = tmp_path / "hub"
    short, ended, unknown = f"{REPOSITORY}#2", f"{REPOSITORY}#3", "other/app#1"
    offsets = {REF: len(BEGUN), short: len(BEGUN) + 1, ended: len(BEGUN), unknown: 5}
    replicate(state, BEGUN)
    replicate(state, BEGUN, short)
    replicate(state, BEGUN + ENDED, ended)
    join(state)
    register(state, report(offsets=offsets))
    assert channel.claims(daemon, state, "beta") == claims.ClaimSnapshot(
        A, 1, tuple(sorted(offsets.items())), frozenset({REF}), frozenset({short, ended, unknown}), frozenset())


def test_snapshot_carries_legacy_references(daemon, tmp_path):
    state = tmp_path / "hub"
    join(state)
    register(state, legacy(TWO))
    assert channel.claims(daemon, state, "beta") == claims.ClaimSnapshot(
        None, 0, (), frozenset(), frozenset(), frozenset({TWO}))


def test_a_replica_line_with_a_value_of_a_wrong_type_is_incomplete(daemon, tmp_path):
    data = BEGUN + b'{"step":["merge"],"result":"ok"}\n' + ENDED
    replicate(tmp_path / "hub", data)
    assert claims.begun_state(daemon, tmp_path / "hub", "beta", REF, len(data)) == "incomplete"
