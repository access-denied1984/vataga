"""Reconciling the holds a loss left (W8): `vataga/engine/fleet/reconcile.py`, `ledger.reconcile` and the poll that carries the
runner's report. A report is played through the real poll route; the hub's ledger, stores and commands are real. Nothing here reads
a replica of the runner's journals: there is none."""
import json
import time
from types import SimpleNamespace

import pytest

from tests.engine.test_fleet_writers import APP, clean, hub_text, load, online      # noqa: F401 (`clean` is autouse)
from tests.engine.test_loss_holds import EPOCH, SHA, Loss
from vataga.engine import run
from vataga.engine.fleet import channel, claims, loss, reconcile, routes, runner as runner_, store, writers
from vataga.engine.journal import Journal
from vataga.engine.writes import context, ledger, legacy, scopes

REF = f"{APP}#1"
HANDLE = "h1"
OTHER = "f0" * 16
ID = f"legacy:{REF}:{HANDLE}"
GENERATION = [1, "alpha", 3]


def handle(handle=HANDLE, reference=REF, stopped=False, generation=GENERATION):
    return {"reference": reference, "handle": handle, "generation": generation, "stopped": stopped}


class Fleet(Loss):
    def __init__(self, root, **kept):
        super().__init__(root, **kept)
        self.server.clock = time.time
        self.server.daemon = SimpleNamespace(log=lambda *args: None)
        self.logged = []
        self.seq = 0

    def poll(self, seq=None, epoch=EPOCH, unprotected=None, machine="beta"):
        self.seq = self.seq + 1 if seq is None else seq
        body = {"machine": machine, "runner_epoch": epoch, "poll_seq": self.seq, "begun_offsets": {}}
        if unprotected is not None:
            body["unprotected"] = unprotected
        sha = store.machines(self.state)[machine].token_sha256
        status, answer = routes.handle_poll(self.server, {":machine": machine, ":machine_sha256": sha}, json.dumps(body).encode())
        assert status == 200
        return answer

    def incident_rows(self):
        return list(loss.incidents(self.state).items())

    def ask(self):
        return self.incident()[1]["ask"]

    def lost(self):
        """The runner reports once, is lost (its leases are removed), and the hold is in place with an ask the runner is given."""
        self.poll()
        assert self.secure().done
        assert self.poll()["unprotected"]["asks"] == [self.ask()]

    def report(self, handles=(), asks=None, incomplete=(), **more):
        return self.poll(unprotected={"asks": [self.ask()] if asks is None else asks, "incomplete": list(incomplete),
                                      "handles": list(handles)}, **more)

    def step(self):
        reconcile.step(self.server, "alpha", self.logged.append)

    def open_ids(self, repository=APP):
        return [found.op.id for found in ledger.open_ops(self.state, repository)]


@pytest.fixture
def fleet(tmp_path):
    return Fleet(tmp_path)


@pytest.fixture
def remote(tmp_path, monkeypatch):
    found = Fleet(tmp_path, writer="gamma")
    monkeypatch.setattr(channel, "await_result", lambda state, id, seconds: store.result_of(state, id))
    return found


# ---- the ledger step

def op():
    return reconcile.op_of(APP, REF, HANDLE, GENERATION)


def test_the_ledger_registers_the_operations_and_releases_the_hold_in_one_step(tmp_path):
    ledger.hold(tmp_path, APP, "i", "beta", EPOCH)
    assert ledger.reconcile(tmp_path, APP, "i", "beta", EPOCH, [(op(), REF)]) == "released"
    assert ledger.holds(tmp_path, APP) == []
    (found,) = ledger.open_ops(tmp_path, APP)
    assert found.legacy and found.reference == REF
    assert (found.op.id, found.op.repository, found.op.port, found.op.method, found.op.scopes, found.op.generation, found.op.digest,
            found.op.detail) == (ID, APP, "run", "legacy", ("repo",), tuple(GENERATION), "", {"handle": HANDLE})
    assert isinstance(ledger.admit(tmp_path, scopes.Op("w", APP, "tracker", "comment", ("issue:1",), (1, "alpha", 3), "d", {}), REF), ledger.Held)


def test_a_hold_is_released_with_no_operation_when_nothing_is_reported(tmp_path):
    ledger.hold(tmp_path, APP, "i", "beta", EPOCH)
    assert ledger.reconcile(tmp_path, APP, "i", "beta", EPOCH, []) == "released" and ledger.open_ops(tmp_path, APP) == []


def test_a_repeat_writes_nothing_and_a_hold_that_is_not_there_is_not_released(tmp_path):
    ledger.hold(tmp_path, APP, "i", "beta", EPOCH)
    assert ledger.reconcile(tmp_path, APP, "i", "beta", EPOCH, [(op(), REF)]) == "released"
    lines = (tmp_path / "writes").glob("*.jsonl")
    size = sum(file.stat().st_size for file in lines)
    assert ledger.reconcile(tmp_path, APP, "i", "beta", EPOCH, [(op(), REF)]) == "not held"
    assert ledger.reconcile(tmp_path, "owner/never", "i", "beta", EPOCH, []) == "not held"
    assert sum(file.stat().st_size for file in (tmp_path / "writes").glob("*.jsonl")) == size


def test_an_operation_open_already_is_not_written_twice_after_a_crash(tmp_path, monkeypatch):
    ledger.hold(tmp_path, APP, "i", "beta", EPOCH)
    real = ledger._Ledger.append

    def crash(self, record):
        if record["t"] == "release":
            raise OSError("crash between the operation and the release")
        return real(self, record)
    monkeypatch.setattr(ledger._Ledger, "append", crash)
    with pytest.raises(OSError):
        ledger.reconcile(tmp_path, APP, "i", "beta", EPOCH, [(op(), REF)])
    monkeypatch.setattr(ledger._Ledger, "append", real)
    assert len(ledger.holds(tmp_path, APP)) == 1 and [one.op.id for one in ledger.open_ops(tmp_path, APP)] == [ID]
    assert ledger.reconcile(tmp_path, APP, "i", "beta", EPOCH, [(op(), REF)]) == "released"
    assert [one.op.id for one in ledger.open_ops(tmp_path, APP)] == [ID]


def test_a_handed_over_ledger_releases_nothing_and_only_legacy_operations_are_registered(tmp_path):
    ledger.hold(tmp_path, APP, "i", "beta", EPOCH)
    ledger.handover(tmp_path, APP, "gamma")
    with pytest.raises(ledger.Moved):
        ledger.reconcile(tmp_path, APP, "i", "beta", EPOCH, [])
    assert len(ledger.holds(tmp_path, APP)) == 1
    with pytest.raises(ValueError):
        ledger.reconcile(tmp_path, APP, "i", "beta", EPOCH, [(scopes.Op("x", APP, "tracker", "comment", ("repo",), (0, "", 0), "", {}), REF)])


# ---- the hub is the writer

def test_a_complete_report_after_the_loss_registers_the_running_handle_and_releases_the_hold(fleet):
    fleet.lost()
    fleet.report([handle()])
    fleet.step()
    assert fleet.holds() == [] and fleet.open_ids() == [ID]
    (found,) = ledger.open_ops(fleet.state, APP)
    assert found.op.detail == {"handle": HANDLE} and found.op.generation == tuple(GENERATION) and found.legacy
    assert not (fleet.state / "replica").exists()       # nothing of the runner's journals was needed
    assert fleet.incident()[1]["released"] == {APP: "alpha"}


def test_the_registered_handle_holds_the_overlapping_writes_until_its_runner_confirms_it_stopped(fleet):
    fleet.lost()
    fleet.report([handle()])
    fleet.step()
    write = scopes.Op("w", APP, "tracker", "comment", ("issue:1",), (1, "alpha", 3), "d", {})
    assert isinstance(ledger.admit(fleet.state, write, REF), ledger.Held)
    fleet.report([handle()])        # still running: nothing is settled
    fleet.step()
    assert fleet.open_ids() == [ID]
    fleet.report([handle(stopped=True)])
    fleet.step()
    assert fleet.open_ids() == [] and ledger.admit(fleet.state, write, REF) == ledger.Granted("w")
    assert [r["by"] for r in map(json.loads, next((fleet.state / "writes").glob("*.jsonl")).read_text().splitlines()) if r.get("t") == "settle"] == ["call"]
    assert reconcile.load(fleet.state)["registered"] == {}


def test_the_hub_keeps_asking_while_a_registered_handle_waits_for_its_confirmation(fleet):
    fleet.lost()
    fleet.report([handle()])
    fleet.step()
    assert fleet.poll()["unprotected"]["asks"] == [reconcile.SETTLE]
    fleet.report([handle(stopped=True)])
    fleet.step()
    assert fleet.poll()["unprotected"]["asks"] == []


def test_a_report_that_lists_a_handle_stopped_at_once_registers_nothing(fleet):
    fleet.lost()
    fleet.report([handle(stopped=True)])
    fleet.step()
    assert fleet.holds() == [] and fleet.open_ids() == []


def test_the_report_of_a_runner_that_is_not_asked_yet_releases_nothing(fleet):
    fleet.poll()
    assert fleet.secure().done
    fleet.report([handle()], asks=[])       # sampled before the hold was in place for the runner: it did not echo the ask
    fleet.report([handle()], asks=["0" * 32])
    fleet.step()
    assert len(fleet.holds()) == 1 and fleet.open_ids() == []


def test_a_report_of_another_epoch_releases_nothing(fleet):
    fleet.lost()
    fleet.report([handle()], epoch=OTHER)       # the runner's state was lost: another runner
    fleet.step()
    assert len(fleet.holds()) == 1 and fleet.open_ids() == []


def test_a_runner_that_never_sent_a_sequenced_report_is_never_reconciled(fleet):
    assert fleet.secure().done
    assert fleet.incident()[1]["epoch"] == loss.UNREPORTED
    fleet.report([])
    fleet.step()
    assert len(fleet.holds()) == 1


def test_an_incomplete_repository_keeps_its_hold(fleet):
    fleet.lost()
    fleet.report([], incomplete=[APP])
    fleet.step()
    assert len(fleet.holds()) == 1
    fleet.report([])
    fleet.step()
    assert fleet.holds() == []


def test_stale_replayed_and_reordered_reports_decide_nothing(fleet):
    fleet.lost()        # polls 1 to 3
    fleet.report([handle()], seq=5, incomplete=[APP])
    fleet.report([], seq=5)         # a replay of seq 5 that claims there is nothing
    fleet.report([], seq=4)         # a report delayed past seq 5
    fleet.step()
    assert len(fleet.holds()) == 1 and reconcile.load(fleet.state)["reports"]["beta"]["incomplete"] == [APP]
    fleet.report([handle()], seq=6)
    fleet.step()
    assert fleet.holds() == [] and fleet.open_ids() == [ID]


def test_a_report_that_is_not_well_formed_is_not_kept(fleet):
    fleet.lost()
    for bad in ({"asks": [fleet.ask()], "incomplete": [], "handles": [{"reference": REF, "handle": "", "generation": GENERATION, "stopped": False}]},
                {"asks": [fleet.ask()], "incomplete": [], "handles": [{"reference": REF, "handle": "h", "generation": [1], "stopped": False}]},
                {"asks": [fleet.ask()], "incomplete": []}, {"asks": "x", "incomplete": [], "handles": []}):
        fleet.poll(unprotected=bad)
    fleet.step()
    assert len(fleet.holds()) == 1 and "beta" not in reconcile.load(fleet.state)["reports"]


def test_no_handle_is_made_up(fleet):
    fleet.lost()
    fleet.report([handle(reference="owner/other#4", handle="x")])       # another repository's handle: not this hold's
    fleet.step()
    assert fleet.holds() == [] and fleet.open_ids() == []


def test_a_repeated_pass_and_a_crash_before_the_release_change_nothing_twice(fleet, monkeypatch):
    fleet.lost()
    fleet.report([handle()])
    real = ledger.reconcile

    def crash(*args):
        raise OSError("crash")
    monkeypatch.setattr(ledger, "reconcile", crash)
    fleet.step()
    assert len(fleet.holds()) == 1 and fleet.logged
    note = reconcile.load(fleet.state)["registered"][ID]
    assert note["confirmed"] is False
    monkeypatch.setattr(ledger, "reconcile", real)
    fleet.report([handle(stopped=True)])        # the runner has seen it stop meanwhile: the noted handle is registered all the same
    fleet.step()
    assert fleet.holds() == [] and fleet.open_ids() == [ID]
    fleet.report([handle(stopped=True)])
    fleet.step()
    fleet.step()
    assert fleet.open_ids() == []


def test_a_crash_between_the_release_and_its_confirmation_still_settles_the_handle_when_its_runner_confirms(fleet, monkeypatch):
    fleet.lost()
    fleet.report([handle()])

    def crash(*args):
        raise OSError("crash")
    real = reconcile._confirm
    monkeypatch.setattr(reconcile, "_confirm", crash)
    fleet.step()
    assert fleet.holds() == [] and fleet.open_ids() == [ID]
    assert reconcile.load(fleet.state)["registered"][ID]["confirmed"] is False
    monkeypatch.setattr(reconcile, "_confirm", real)
    fleet.report([handle()])
    fleet.step()
    assert reconcile.load(fleet.state)["registered"][ID]["confirmed"] is True
    fleet.report([handle(stopped=True)])
    fleet.step()
    assert fleet.open_ids() == [] and reconcile.load(fleet.state)["registered"] == {}


def test_a_confirmation_in_the_report_that_registered_it_settles_nothing_and_a_replaced_epoch_does_not_settle(fleet):
    fleet.lost()
    fleet.report([handle()])
    fleet.step()
    fleet.report([handle(stopped=True)], epoch=OTHER)       # another runner says so: no confirmation
    fleet.step()
    assert fleet.open_ids() == [ID]


def test_the_asks_end_with_the_last_hold_and_the_hub_keeps_asking_while_one_is_left(fleet):
    fleet.lost()
    assert fleet.poll()["unprotected"]["asks"] == [fleet.ask()]
    fleet.report([])
    fleet.step()
    assert fleet.poll()["unprotected"]["asks"] == []


def test_a_hold_of_each_loss_waits_for_a_report_that_echoes_its_own_ask(fleet):
    fleet.lost()
    (first, row), = fleet.incident_rows()
    fleet.report([])
    fleet.step()
    assert fleet.holds() == []
    assert fleet.secure().done      # the machine is lost again (a movement after a movement): a second incident and hold
    second = next(id for id in loss.incidents(fleet.state) if id != first)
    asks = fleet.poll()["unprotected"]["asks"]
    assert asks == [loss.incidents(fleet.state)[second]["ask"]]
    fleet.report([], asks=[row["ask"]])     # the ask of the first loss is not the second's
    fleet.step()
    assert len(fleet.holds()) == 1
    fleet.report([], asks=asks)
    fleet.step()
    assert fleet.holds() == []


# ---- the writer is another machine

def installed(remote):
    """The runner reported once; the loss is secured with the remote writer's acknowledgement; the runner is asked."""
    remote.poll()
    assert not remote.secure().done
    remote.answer()
    assert remote.secure().done
    assert remote.poll()["unprotected"]["asks"] == [remote.ask()]


def test_a_remote_writer_is_told_to_register_and_release_and_settles_on_its_runner_s_word(remote, tmp_path):
    installed(remote)
    remote.report([handle()])
    remote.step()
    ((kind, args),) = remote.commands()
    assert kind == "reconcile" and args["incident"] == remote.incident()[0] and [one["op"]["id"] for one in args["ops"]] == [ID]
    remote.step()       # nothing is sent twice while the command waits
    assert len(remote.commands()) == 1
    other = tmp_path / "gamma"
    ledger.hold(other, APP, remote.incident()[0], "beta", EPOCH)
    daemon = SimpleNamespace(fleet=SimpleNamespace(state=other, name="gamma"))
    command = store.pending(remote.state, "gamma")[0]
    outcome, detail = runner_.handle_reconcile(daemon, command.args)
    assert outcome == "ok" and detail["body"]["result"] == "released" and detail["body"]["writer"] == "gamma"
    store.record_result(remote.state, store.Result(command.id, outcome, detail, store.now_text()), 100)
    remote.step()
    assert remote.incident()[1]["released"] == {APP: "gamma"} and [one.op.id for one in ledger.open_ops(other, APP)] == [ID]
    assert reconcile.load(remote.state)["registered"][ID]["confirmed"] is True
    remote.report([handle(stopped=True)])
    remote.step()
    settles = [args for kind, args in remote.commands() if kind == "settle"]
    assert settles == [{"repository": APP, "id": ID, "outcome": "done", "result": None}]
    assert reconcile.load(remote.state)["registered"] == {}


def test_a_settle_that_did_not_reach_the_remote_writer_keeps_the_record_and_is_asked_again(remote, monkeypatch):
    from vataga.engine.fleet import hub
    installed(remote)
    remote.report([handle()])
    remote.step()
    reconcile._change(remote.state, lambda data: [rec.__setitem__("confirmed", True) for rec in data["registered"].values()])
    remote.report([handle(stopped=True)])
    monkeypatch.setattr(hub.RelayWriter, "_call", lambda self, *args, **kw: (500, {"error": "down"}))
    remote.step()
    assert list(reconcile.load(remote.state)["registered"]) == [ID]
    monkeypatch.undo()
    remote.step()
    assert reconcile.load(remote.state)["registered"] == {}
    assert [args["id"] for kind, args in remote.commands() if kind == "settle"] == [ID]


def test_a_remote_writer_that_refuses_is_asked_again_and_answering_for_another_hold_releases_nothing(remote):
    installed(remote)
    remote.report([])
    remote.step()
    first = store.pending(remote.state, "gamma")[0]
    store.record_result(remote.state, store.Result(first.id, "refused", {"reason": "the write ledger cannot be read"}, store.now_text()), 100)
    remote.step()
    assert "released" not in remote.incident()[1] and any("did not reconcile" in line for line in remote.logged)
    remote.step()
    second = [command for command in store.pending(remote.state, "gamma") if command.kind == "reconcile" and command.id != first.id]
    assert len(second) == 1
    body = {"result": "released", "writer": "gamma", "incident": "loss-other", "runner": "beta", "epoch": EPOCH}
    store.record_result(remote.state, store.Result(second[0].id, "ok", {"status": 200, "body": body}, store.now_text()), 100)
    remote.step()
    assert "released" not in remote.incident()[1]


def test_an_offline_remote_writer_is_not_asked(remote):
    installed(remote)
    remote.report([])
    channel.SEEN["gamma"] = -10_000.0
    remote.step()
    assert [kind for kind, _ in remote.commands()] == []


def test_nothing_is_reconciled_while_a_handover_of_the_repository_is_pending(fleet):
    fleet.lost()
    fleet.report([handle()])
    writers.set_handoff(fleet.state, APP, {"to": "gamma", "sent": True, "command": None, "reason": ""})
    fleet.step()
    assert len(fleet.holds()) == 1 and fleet.open_ids() == []
    writers.set_handoff(fleet.state, APP, None)
    fleet.step()
    assert fleet.holds() == []


# ---- the runner's report

def runner_world(tmp_path, monkeypatch, state=None):
    loaded = load(tmp_path / "set", hub_text(tmp_path, 'machines = ["beta", "gamma"]\nwriter = "alpha"\n'))
    state = state or tmp_path / "runner-state"
    homes = {"agent": tmp_path / "agents", "command": tmp_path / "checks"}
    engine = SimpleNamespace(loaded=loaded)
    daemon = SimpleNamespace(served=lambda: [APP], engine=lambda repository: engine if repository == APP else None)
    monkeypatch.setattr(run, "legacy_homes", lambda found: homes)
    monkeypatch.setattr(context, "_source", lambda reference: (1, "alpha", 3))
    return loaded, state, homes, daemon


def started(handle=HANDLE, **more):
    return {"started": "work", "handle": handle, "runs": "agent", "source": "engine", **more}


def test_the_runner_reports_the_handles_it_sees_without_a_run_token(tmp_path, monkeypatch):
    loaded, state, homes, daemon = runner_world(tmp_path, monkeypatch)
    for name in ("h1", "h2", "h3"):
        (homes["agent"] / name).mkdir(parents=True)
    token = "tok-5f0c1b2a9d7e4c3b8a6f"
    (homes["agent"] / "h1" / "agent.json").write_text(json.dumps({"pid": 99999999, "run_token": token}))
    (homes["agent"] / "h2" / "agent.json").write_text("{")
    (homes["agent"] / "h3" / legacy.SETTLED).touch()        # settled by this machine: confirmed before, not looked at again
    # what makes a tree stopped is `writes/legacy`'s own, tested there: here a record that cannot be read is the one not confirmed
    monkeypatch.setattr(legacy, "stopped", lambda home, name, now: (home / name).read_text() != "{")
    journal = Journal(APP, "1", state)
    for entry in (started("h1"), started("h2"), started("h3"), started("h4", isolation="bubblewrap"), started("gone")):
        journal.append(entry)
    found = reconcile.sample(daemon, state, ["a1"], now=time.time())
    assert found["asks"] == ["a1"] and found["incomplete"] == []
    assert {(one["handle"], one["stopped"]) for one in found["handles"]} == {("h1", True), ("h2", False), ("h3", True)}
    assert all(one["reference"] == REF and one["generation"] == [1, "alpha", 3] for one in found["handles"])
    assert token not in json.dumps(found)
    assert reconcile.parsed(found) is not None


def test_a_repository_the_runner_cannot_read_is_reported_incomplete(tmp_path, monkeypatch):
    loaded, state, homes, daemon = runner_world(tmp_path, monkeypatch)
    Journal(APP, "1", state).append(started())
    Journal("owner/unserved", "1", state).append(started())
    found = reconcile.sample(daemon, state, [], now=time.time())
    assert found["incomplete"] == ["owner/unserved"]
    original = Journal.read
    monkeypatch.setattr(Journal, "read", lambda self: (_ for _ in ()).throw(UnicodeDecodeError("utf-8", b"", 0, 1, "bad")) if self.repository == APP else original(self))
    assert reconcile.sample(daemon, state, [], now=time.time())["incomplete"] == [APP, "owner/unserved"]
