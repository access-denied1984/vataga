"""A writer handover carries every repository hold to the new writer (W8): `ledger.handover`, the `handoff` and `hold`
writer commands and the hub's `_carry`."""
import hashlib
import multiprocessing
from types import SimpleNamespace

import pytest

from tests.engine import held_leases
from tests.engine.test_fleet_writers import APP, LEASE_TERM, REF, Moving, clean, handoff     # noqa: F401 (`clean` is autouse)
from tests.engine.test_write_ledger import REFERENCE, REPOSITORY, kinds, op
from vataga.engine.fleet import channel, runner as runner_, store, writers
from vataga.engine.writes import ledger

KEY = ("loss-1", "gamma", "e1")
ROW = {"incident": "loss-1", "runner": "gamma", "epoch": "e1", "open": []}


def hold_args(**changes):
    return {"repository": APP, **ROW, **changes}


def daemon_of(state, name):
    return SimpleNamespace(fleet=SimpleNamespace(state=state, name=name))


def holds_of(state, repository=APP):
    return [(ack.incident, ack.runner, ack.epoch, ack.open) for ack in ledger.holds(state, repository)]


# ---- the ledger

def test_a_handover_lists_the_holds_in_the_same_step_and_keeps_them(tmp_path):
    ledger.admit(tmp_path, op("a"), REFERENCE)
    ledger.hold(tmp_path, REPOSITORY, *KEY)
    ledger.hold(tmp_path, REPOSITORY, "loss-0", "delta", "e9")
    ledger.settle(tmp_path, REPOSITORY, "a", "done")
    status, found = ledger.handover(tmp_path, REPOSITORY, "beta")
    assert status == "handed"
    assert [(ack.incident, ack.open) for ack in found] == [("loss-0", ("a",)), ("loss-1", ("a",))]
    assert holds_of(tmp_path, REPOSITORY) == [(a.incident, a.runner, a.epoch, a.open) for a in found]      # retained at the source
    again, same = ledger.handover(tmp_path, REPOSITORY, "beta")
    assert again == "already" and same == found


def test_open_ops_hand_nothing_over_but_still_list_the_holds(tmp_path):
    ledger.admit(tmp_path, op("a"), REFERENCE)
    ledger.hold(tmp_path, REPOSITORY, *KEY)
    status, found = ledger.handover(tmp_path, REPOSITORY, "beta")
    assert status == "open ops" and len(found) == 1 and "handed_over" not in kinds(tmp_path)


def test_a_new_hold_and_a_release_on_a_handed_over_ledger_are_moved(tmp_path):
    ledger.hold(tmp_path, REPOSITORY, *KEY)
    ledger.hand_over(tmp_path, REPOSITORY, "beta")
    with pytest.raises(ledger.Moved, match="writer moved to beta"):
        ledger.hold(tmp_path, REPOSITORY, "loss-2", "gamma", "e1")
    with pytest.raises(ledger.Moved):
        ledger.release_hold(tmp_path, REPOSITORY, *KEY)
    assert ledger.hold(tmp_path, REPOSITORY, *KEY).status == "already"      # a repeat is still answered
    assert len(ledger.holds(tmp_path, REPOSITORY)) == 1 and kinds(tmp_path).count("hold") == 1


def test_a_carried_hold_keeps_the_source_ids_and_is_accepted_after_a_handover_away(tmp_path):
    ledger.hand_over(tmp_path, REPOSITORY, "beta")          # this ledger was the writer once
    ack = ledger.hold(tmp_path, REPOSITORY, *KEY, carried=("x", "y"))
    assert (ack.status, ack.open) == ("held", ("x", "y"))
    assert ledger.hold(tmp_path, REPOSITORY, *KEY, carried=("x", "y")).status == "already"
    ledger.take_over(tmp_path, REPOSITORY)
    answer = ledger.admit(tmp_path, op("n"), REFERENCE)
    assert isinstance(answer, ledger.Held) and "loss-1" in answer.reason


def test_a_hold_carried_survives_a_restart(tmp_path):
    ledger.hold(tmp_path, REPOSITORY, *KEY, carried=("x",))
    assert holds_of(tmp_path, REPOSITORY) == [(*KEY, ("x",))]       # the state is rebuilt from the file on every call


def _race(state, start, found, what):
    start.wait()
    if what == "hold":
        try:
            found.put((what, ledger.hold(state, REPOSITORY, *KEY).status))
        except ledger.Moved:
            found.put((what, "moved"))
    else:
        found.put((what, [ack.incident for ack in ledger.handover(state, REPOSITORY, "beta")[1]]))


def test_a_hold_racing_the_handover_is_carried_or_moved_never_lost(tmp_path):
    fork = multiprocessing.get_context("fork")
    for attempt in range(20):
        state, start, found = tmp_path / str(attempt), fork.Barrier(2), fork.Queue()
        racers = [fork.Process(target=_race, args=(state, start, found, what)) for what in ("hold", "hand")]
        for racer in racers:
            racer.start()
        answers = dict(found.get(timeout=10) for _ in racers)
        for racer in racers:
            racer.join(10)
        assert (answers["hold"] == "held") == (answers["hand"] == ["loss-1"]), answers
        assert (answers["hold"] == "moved") == (answers["hand"] == []), answers


# ---- the writer commands

def test_the_handoff_command_lists_the_holds_and_names_the_writer(tmp_path):
    ledger.hold(tmp_path, APP, *KEY)
    result = runner_.handle_handoff(daemon_of(tmp_path, "beta"), {"repository": APP, "to": "alpha"})
    assert result == ("ok", {"status": 200, "body": {"result": "handed", "writer": "beta", "holds": [ROW]}})
    again = runner_.handle_handoff(daemon_of(tmp_path, "beta"), {"repository": APP, "to": "alpha"})
    assert again[1]["body"]["result"] == "already" and again[1]["body"]["holds"] == [ROW]


def test_the_hold_command_carries_and_a_moved_ledger_refuses_a_new_hold(tmp_path):
    daemon = daemon_of(tmp_path, "beta")
    assert runner_.handle_hold(daemon, hold_args(open=["x"]))[1]["body"]["open"] == ["x"]
    runner_.handle_handoff(daemon, {"repository": APP, "to": "alpha"})
    refused = runner_.handle_hold(daemon, hold_args(incident="loss-2", open=None))
    assert refused == ("refused", {"reason": "writer moved to alpha"})
    assert runner_.handle_hold(daemon, hold_args(open=["x"]))[1]["body"]["result"] == "already"


@pytest.mark.parametrize("bad", [{"open": "x"}, {"open": [1]}])
def test_the_hold_command_refuses_ids_that_are_not_text(tmp_path, bad):
    assert runner_.handle_hold(daemon_of(tmp_path, "beta"), hold_args(**bad))[0] == "refused"
    assert holds_of(tmp_path) == []


# ---- the hub

def moving_with_holds(tmp_path, old, new, *holds):
    moving = Moving(tmp_path, old, new)
    if old == "alpha":
        for key in holds:
            ledger.hold(moving.state, APP, *key)
    return moving


def hold_commands(moving, name):
    return [command.args for command in store.pending(moving.state, name) if command.kind == "hold"]


def ack(moving, name, row=ROW, **body):
    """The new writer's acknowledgement of the oldest pending `hold` command."""
    command = next(found for found in store.pending(moving.state, name) if found.kind == "hold")
    base = {"result": "held", **row, "writer": name}
    store.record_result(moving.state, store.Result(command.id, "ok", {"status": 200, "body": {**base, **body}},
                                                   store.now_text()), 100)


def test_every_hold_reaches_the_new_writer_before_the_table_and_the_handoff_move(tmp_path):
    moving = moving_with_holds(tmp_path, "alpha", "beta", KEY, ("loss-2", "delta", "e2"))
    held_leases.hold(moving.state, REF, "gamma", LEASE_TERM)
    moving.tick()
    assert moving.writer() == "alpha" and moving.waiting().startswith("handoff waiting: writer beta has not acknowledged")
    assert [(args["incident"], args["open"]) for args in hold_commands(moving, "beta")] == [("loss-1", [])]
    assert moving.commands() == [("hold", hold_args())]         # no handoff, no fence yet: beta admits nothing
    ack(moving, "beta")
    moving.tick()
    assert moving.writer() == "alpha"
    assert [args["incident"] for args in hold_commands(moving, "beta")] == ["loss-2"]
    ack(moving, "beta", {**ROW, "incident": "loss-2", "runner": "delta", "epoch": "e2"})
    moving.tick()
    assert moving.writer() == "beta" and moving.waiting() is None
    assert [kind for kind, args in moving.commands()] == ["handoff", "fence"]
    assert len(holds_of(moving.state)) == 2 and ledger.handed_over(moving.state, APP) == "beta"     # the source keeps them


def test_holds_installed_before_the_handover_are_all_carried_to_the_hub(tmp_path):
    moving = Moving(tmp_path, "beta", "alpha")
    held_leases.hold(moving.state, REF, "gamma", LEASE_TERM)
    moving.tick()
    moving.answer("handed", holds=[ROW, {**ROW, "incident": "loss-2", "open": ["a", "b"]}])
    moving.tick()
    assert moving.writer() == "alpha" and moving.waiting() is None
    assert holds_of(moving.state) == [("loss-1", "gamma", "e1", ()), ("loss-2", "gamma", "e1", ("a", "b"))]
    answer = ledger.admit(moving.state, op("n", generation=(1, "alpha", 1)), REF)
    assert isinstance(answer, ledger.Held) and "loss-1" in answer.reason         # the new writer admits nothing past them


def test_a_crash_after_the_holds_are_installed_completes_without_installing_twice(tmp_path, monkeypatch):
    moving = Moving(tmp_path, "beta", "alpha")
    moving.tick()
    moving.answer("handed", holds=[ROW])
    monkeypatch.setattr(writers, "move", lambda *args: (_ for _ in ()).throw(OSError("crash")))
    moving.tick()
    assert moving.writer() == "beta" and "crash" in moving.logs[-1] and len(holds_of(moving.state)) == 1
    monkeypatch.undo()
    moving.tick()
    assert moving.writer() == "alpha" and moving.waiting() is None
    assert kinds(moving.state).count("hold") == 1


def test_the_transfer_in_progress_survives_a_restart_and_a_late_ack_is_taken_once(tmp_path):
    moving = moving_with_holds(tmp_path, "alpha", "beta", KEY)
    moving.tick()
    first = [command.id for command in store.pending(moving.state, "beta")]
    moving.hub = type(moving.hub)(moving.loaded, moving.state, moving.folder / "machine.toml")      # the daemon restarted
    moving.tick()
    assert [command.id for command in store.pending(moving.state, "beta")] == first         # not asked twice
    ack(moving, "beta")                                                                      # the answer comes late
    moving.tick()
    assert moving.writer() == "beta"


@pytest.mark.parametrize("body", [
    {"open": ["other"]},                    # other ids than were carried
    {"incident": "loss-9"},                 # another hold
    {"writer": "gamma"},                    # not the new writer
    {"result": "refused"},
    {"result": None},
])
def test_an_acknowledgement_that_does_not_match_moves_nothing_and_is_asked_again(tmp_path, body):
    moving = moving_with_holds(tmp_path, "alpha", "beta", KEY)
    moving.tick()
    ack(moving, "beta", **body)
    moving.tick()
    assert moving.writer() == "alpha" and "did not acknowledge" in moving.waiting()
    moving.tick()
    assert len(hold_commands(moving, "beta")) == 1          # a fresh command, the wrong answer is not taken for it
    ack(moving, "beta")
    moving.tick()
    assert moving.writer() == "beta"


def test_a_refusal_of_the_hold_keeps_the_writer_and_says_why(tmp_path):
    moving = moving_with_holds(tmp_path, "alpha", "beta", KEY)
    moving.tick()
    command = store.pending(moving.state, "beta")[0]
    store.record_result(moving.state, store.Result(command.id, "refused", {"reason": "the write ledger cannot be read"},
                                                   store.now_text()), 100)
    moving.tick()
    assert moving.writer() == "alpha" and "the write ledger cannot be read" in moving.waiting()


def test_an_offline_new_writer_gets_nothing_and_the_writer_stays(tmp_path, monkeypatch):
    moving = moving_with_holds(tmp_path, "alpha", "beta", KEY)
    monkeypatch.setattr(channel, "online", lambda machine, loaded: False)
    moving.tick()
    assert moving.writer() == "alpha" and moving.waiting() == "handoff waiting: writer beta is offline"
    assert moving.commands() == []
    monkeypatch.undo()
    moving.seen("beta")
    moving.tick()
    assert [kind for kind, args in moving.commands()] == ["hold"]


@pytest.mark.parametrize("body", [
    {"writer": "beta"},                                         # no holds listed at all
    {"writer": "beta", "holds": "none"},
    {"writer": "beta", "holds": [{"incident": "i"}]},
    {"writer": "beta", "holds": [{**ROW, "open": [1]}]},
    {"writer": "delta", "holds": []},                           # not from the old writer
])
def test_an_answer_whose_holds_cannot_be_read_hands_nothing_to_the_new_writer(tmp_path, body):
    moving = Moving(tmp_path, "beta", "gamma")
    moving.tick()
    command = store.pending(moving.state, "beta")[0]
    store.record_result(moving.state, store.Result(command.id, "ok", {"status": 200, "body": {"result": "handed", **body}},
                                                   store.now_text()), 100)
    moving.tick()
    assert moving.writer() == "beta" and "its holds cannot be read" in moving.waiting()
    assert moving.commands("gamma") == []
    moving.tick()
    assert moving.commands() == [handoff("gamma")]          # the old writer is asked again: `already` lists them


def test_no_token_is_written_with_a_transfer(tmp_path):
    moving = moving_with_holds(tmp_path, "alpha", "beta", KEY)
    secret = "tok-secret-7f3a"
    machine = store.machines(moving.state)["beta"]
    store.save_machine(moving.state, store.Machine(**{**machine.__dict__, "token_sha256": hashlib.sha256(secret.encode()).hexdigest()}))
    moving.tick()
    text = "".join(path.read_text() for path in (moving.state / "fleet").glob("*.json"))
    assert "transfer" in text and secret not in text
