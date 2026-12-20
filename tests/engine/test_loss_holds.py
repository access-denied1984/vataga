"""Holds before a runner is lost (W8): `vataga/engine/fleet/loss.py` and its callers, the revocation route and the
admission barrier. Every test goes through the real stores, ledger and commands; only the remote writer's answer is played."""
import json
from types import SimpleNamespace

import pytest

from tests.engine.test_fleet_writers import APP, LEASE_TERM, clean, hub_text, load, online      # noqa: F401 (`clean` is autouse)
from vataga.engine import settings
from vataga.engine.fleet import admission, channel, claims, loss, routes, store, writers
from vataga.engine.fleet.ports import Hold
from vataga.engine.writes import ledger

SHA = "f" * 64
EPOCH = "a" * 32


class Loss:
    """The hub `alpha` and the machines `beta` (the runner to lose), `gamma` and `delta`; the repository is isolation-required
    (two machines may run it) and `writer` names its writer."""

    def __init__(self, root, writer="alpha", extra=""):
        self.state = root / "state"
        self.loaded = load(root / "set", hub_text(root, f'machines = ["beta", "gamma"]\nwriter = "{writer}"\n') + extra)
        self.server = SimpleNamespace(state=self.state, loaded=self.loaded, daemon=None)
        for name in ("alpha", "beta", "gamma", "delta"):
            store.save_machine(self.state, store.Machine(name, name * 8 if name != "beta" else SHA, store.now_text(), None, hub=name == "alpha"))
        for name in ("beta", "gamma", "delta"):
            online(self.state, name)
        self.ran = []

    def secure(self, machine="beta", kind="revocation"):
        return loss.secure(self.server, machine, kind, lambda: self.ran.append(machine) or "ran")

    def incident(self):
        (found,) = loss.incidents(self.state).items()
        return found

    def holds(self, repository=APP):
        return [(ack.incident, ack.runner, ack.epoch) for ack in ledger.holds(self.state, repository)]

    def commands(self, name="gamma"):
        return [(command.kind, command.args) for command in store.pending(self.state, name)]

    def answer(self, name="gamma", result="held", **body):
        command = store.pending(self.state, name)[0]
        args = command.args
        found = {"result": result, "writer": name, "open": [], **{key: args[key] for key in ("incident", "runner", "epoch")}, **body}
        store.record_result(self.state, store.Result(command.id, "ok", {"status": 200, "body": found}, store.now_text()), 100)


@pytest.fixture
def local(tmp_path):
    return Loss(tmp_path)


@pytest.fixture
def remote(tmp_path, monkeypatch):
    found = Loss(tmp_path, writer="gamma")
    monkeypatch.setattr(channel, "await_result", lambda state, id, seconds: store.result_of(state, id))      # no waiting in a test
    return found


def report(state, machine="beta", epoch=EPOCH, begun=()):
    assert claims.register(state, machine, store.machines(state)[machine].token_sha256, claims.Report(epoch, 1, tuple(begun))) == "new"


# ---- what is affected

def test_a_loss_that_reaches_no_isolation_required_repository_runs_at_once(tmp_path):
    found = Loss(tmp_path)
    found.server.loaded = load(tmp_path / "plain", hub_text(tmp_path, ""))      # one machine may run it: no boundary
    outcome = found.secure()
    assert outcome.done and found.ran == ["beta"] and loss.incidents(found.state) == {}


def test_a_machine_that_may_not_run_the_repository_is_not_affected(local):
    assert local.secure("delta").done and loss.incidents(local.state) == {}


def test_the_fallback_all_reaches_every_required_repository(tmp_path):
    found = Loss(tmp_path, extra='[isolation]\nrequire = "all"\n')
    assert loss.affected(found.state, found.loaded, "delta", "alpha") == []
    found.server.loaded = load(tmp_path / "fb", hub_text(tmp_path, 'machines = ["beta", "gamma"]\n').replace("poll_wait = 1", 'poll_wait = 1\nfallback = "all"'))
    assert loss.affected(found.state, found.server.loaded, "delta", "alpha") == [APP]


def test_leases_and_claims_reach_a_repository_whatever_the_settings_say(local):
    store.grant(local.state, "owner/gone#1", "delta", LEASE_TERM)
    report(local.state, "delta", begun=[("owner/also-gone#2", 0)])
    assert loss.affected(local.state, local.loaded, "delta", "alpha") == ["owner/also-gone", "owner/gone"]


def test_an_unreadable_claims_file_is_not_a_loss_that_may_proceed(local):
    (local.state / "fleet" / "claims.json").write_text("{")
    outcome = local.secure()
    assert not outcome.done and "cannot be installed" in outcome.reason and local.ran == []


# ---- the hub is the writer

def test_a_loss_without_a_report_installs_the_hold_before_the_transition(local):
    outcome = local.secure()
    id, row = local.incident()
    assert outcome.done and outcome.value == "ran" and row["state"] == "done" and row["epoch"] == loss.UNREPORTED
    assert local.holds() == [(id, "beta", loss.UNREPORTED)]


def test_the_hold_names_the_epoch_of_the_last_report(local):
    report(local.state)
    assert local.secure().done and local.holds()[0][1:] == ("beta", EPOCH)


def test_a_repeat_after_a_crash_reuses_the_incident_and_installs_nothing_twice(local, monkeypatch):
    def crash(*args):
        raise RuntimeError("crash between the hold and the transition")
    real = loss._validate
    monkeypatch.setattr(loss, "_validate", crash)
    with pytest.raises(RuntimeError):
        local.secure()
    assert local.ran == [] and len(local.holds()) == 1
    first = local.incident()[0]
    monkeypatch.setattr(loss, "_validate", real)
    assert local.secure().done and local.ran == ["beta"]
    assert local.incident()[0] == first and len(local.holds()) == 1


def test_a_hold_stays_after_the_loss_and_after_a_movement(local):
    assert local.secure().done
    ledger.handover(local.state, APP, "gamma")
    assert len(ledger.holds(local.state, APP)) == 1


def test_a_ledger_that_cannot_be_read_stops_the_loss(local):
    ledger.hold(local.state, APP, "x", "y", "z")
    for path in (local.state / "writes").glob("*.jsonl"):
        path.write_text('{"repository": "owner/app"}\nnot json\n')
    outcome = local.secure()
    assert not outcome.done and local.ran == []


# ---- another machine is the writer

def test_the_transition_waits_for_the_writers_acknowledgement(remote):
    outcome = remote.secure()
    id, row = remote.incident()
    assert not outcome.done and "has not acknowledged" in outcome.reason and remote.ran == []
    assert remote.commands() == [("hold", {"repository": APP, "incident": id, "runner": "beta", "epoch": loss.UNREPORTED})]
    remote.answer()
    outcome = remote.secure()
    assert outcome.done and remote.ran == ["beta"] and loss.incidents(remote.state)[id]["state"] == "done"
    assert remote.commands() == []


def test_a_repeat_while_the_writer_is_silent_sends_no_second_command(remote):
    remote.secure()
    remote.secure()
    assert len(remote.commands()) == 1


def test_an_offline_writer_gets_nothing_and_the_loss_waits(remote, monkeypatch):
    monkeypatch.setattr(channel, "online", lambda machine, loaded: machine.name != "gamma")
    outcome = remote.secure()
    assert not outcome.done and "writer gamma is offline" in outcome.reason and remote.commands() == [] and remote.ran == []


@pytest.mark.parametrize("change", [{"result": "refused"}, {"writer": "delta"}, {"incident": "other"}, {"runner": "delta"},
                                    {"epoch": "other"}, {"open": "x"}, {"result": None}])
def test_an_uncertain_answer_is_no_acknowledgement(remote, change):
    remote.secure()
    remote.answer(**change)
    outcome = remote.secure()
    assert not outcome.done and remote.ran == [] and remote.commands() == []
    assert not remote.secure().done and len(remote.commands()) == 1         # asked again, once
    remote.answer()
    assert remote.secure().done


def test_a_refused_command_is_asked_again(remote):
    remote.secure()
    command = store.pending(remote.state, "gamma")[0]
    store.record_result(remote.state, store.Result(command.id, "refused", {"reason": "writer moved to delta"}, store.now_text()), 100)
    outcome = remote.secure()
    assert not outcome.done and "writer moved to delta" in outcome.reason
    assert not remote.secure().done and len(remote.commands()) == 1


def test_a_late_reply_to_a_command_given_up_is_used_at_the_next_call(remote):
    assert not remote.secure().done
    remote.answer()                       # the writer answered after the call returned
    assert remote.secure().done and remote.commands() == []


def test_a_writer_that_changes_before_the_transition_is_asked_again(remote, monkeypatch):
    remote.secure()
    remote.answer()
    real = loss._install

    def moved(server, id, hub_name):
        reason = real(server, id, hub_name)
        writers.move(server.state, APP, "alpha")        # the table changes after gamma acknowledged
        return reason
    monkeypatch.setattr(loss, "_install", moved)
    outcome = remote.secure()
    assert not outcome.done and "changed" in outcome.reason and remote.ran == []
    monkeypatch.setattr(loss, "_install", real)
    assert remote.secure().done and len(remote.holds()) == 1       # now installed at the new writer, the hub's own ledger


def test_a_handoff_pending_stops_the_transition(remote):
    remote.secure()
    remote.answer()
    writers.set_handoff(remote.state, APP, {"to": "delta", "sent": False, "command": None, "reason": "x"})
    outcome = remote.secure()
    assert not outcome.done and "handed over" in outcome.reason and remote.ran == []


def test_a_writer_that_is_not_joined_stops_the_loss(remote):
    store.remove_machine(remote.state, "gamma")
    outcome = remote.secure()
    assert not outcome.done and "not a joined machine" in outcome.reason


def test_the_incident_and_the_command_carry_no_token(tmp_path, monkeypatch):
    found = Loss(tmp_path, writer="gamma")
    monkeypatch.setattr(channel, "await_result", lambda state, id, seconds: None)
    (tmp_path / "hub-token").write_text("secret-token-value\n")
    found.secure()
    text = "".join(path.read_text() for path in (found.state / "fleet").glob("*.json"))
    assert "secret-token-value" not in text and "hold" in text


# ---- the admission barrier and what changes meanwhile

def test_no_lease_is_granted_to_the_machine_while_the_incident_is_open(remote):
    remote.secure()
    assert loss.blocked(remote.state, "beta") == remote.incident()[0]
    assert isinstance(admission.grant_if_clear(remote.state, "owner/app#1", "beta", LEASE_TERM), Hold)
    assert isinstance(admission.grant_if_clear(remote.state, "owner/app#1", "delta", LEASE_TERM), store.Lease)
    remote.answer()
    assert remote.secure().done and loss.blocked(remote.state, "beta") is None


def test_adoption_of_a_machine_being_lost_is_no_conflict(remote):
    from vataga.engine.fleet import lease_lifecycle
    remote.secure()
    assert lease_lifecycle.adopt(remote.state, "owner/app#2", "beta", LEASE_TERM) is False
    assert store.leases(remote.state) == {} and not (remote.state / "fleet" / "conflicts.json").exists()


def test_an_unreadable_incident_file_grants_nothing(local):
    (local.state / "fleet").mkdir(exist_ok=True)
    (local.state / "fleet" / "incidents.json").write_text("{")
    with pytest.raises(claims.ClaimStoreError):
        admission.grant_if_clear(local.state, "owner/app#1", "beta", LEASE_TERM)
    assert not local.secure().done


def test_a_repository_the_loss_reaches_after_the_holds_is_held_before_the_transition(local, monkeypatch):
    real = loss._install

    def lagging(server, id, hub_name):
        reason = real(server, id, hub_name)
        store.grant(server.state, "owner/gone#1", "beta", LEASE_TERM)       # a lease (a late report) reveals another repository
        return reason
    monkeypatch.setattr(loss, "_install", lagging)
    outcome = local.secure()
    assert not outcome.done and "owner/gone" in outcome.reason and local.ran == []
    monkeypatch.setattr(loss, "_install", real)
    assert local.secure().done
    assert local.holds("owner/gone") and local.holds()


# ---- the revocation route

def revoke(found, name="beta"):
    return routes.delete_machine(found.server, {}, {":name": name}, b"")


def test_a_revocation_is_refused_until_the_writer_holds_and_then_goes_through(remote):
    status, body = revoke(remote)
    assert status == 409 and body["retry"] and "not revoked yet" in body["error"] and "beta" in store.machines(remote.state)
    remote.answer()
    assert revoke(remote) == (200, {"ok": True}) and "beta" not in store.machines(remote.state)
    assert revoke(remote)[0] == 404


def test_a_revocation_with_the_hub_as_writer_holds_then_removes(local):
    assert revoke(local) == (200, {"ok": True}) and "beta" not in store.machines(local.state) and len(local.holds()) == 1


def test_an_unrelated_machine_is_revoked_without_an_incident(local):
    assert revoke(local, "delta")[0] == 200 and loss.incidents(local.state) == {}


def test_a_failed_transition_reopens_the_incident_and_the_next_call_runs_it(local):
    def broken():
        raise OSError("disk")
    assert not loss.secure(local.server, "beta", "revocation", broken).done
    assert loss.blocked(local.state, "beta") is not None
    assert local.secure().done and local.ran == ["beta"] and loss.blocked(local.state, "beta") is None
