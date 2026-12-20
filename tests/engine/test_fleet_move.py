"""The owner moves a task (C15): `POST /api/task/move` and `vataga machine move`; the target starts at once."""
from tests.engine.fleet_test_ports import start_hub
import json
import threading
from dataclasses import replace

import pytest

from tests.engine.test_daemon import Machine, REPOSITORY
from tests.engine.test_fleet_hub import CAPS
from vataga import cli
from vataga.engine import api
from vataga.engine.fleet import channel, claims, conflicts, lease_lifecycle, reconcile, store
from vataga.engine.writes import ledger as write_ledger, scopes

REF = f"{REPOSITORY}#1"
TERM = (1, "alpha")
EPOCH = "a" * 32


@pytest.fixture
def machine(tmp_path, monkeypatch):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    found = Machine(tmp_path)
    found.hub = (f'machines = ["alpha", "beta", "gamma"]\n[machine]\nname = "alpha"\n[api]\ntoken_file = "{tmp_path / "api.token"}"\n'
                 f'[hub]\nport = 1\n[queue]\nparallel = 2\n')
    found.set(found.hub)
    return found


@pytest.fixture
def server(machine):
    for name in ("alpha", "beta", "gamma"):
        store.save_machine(machine.state, store.Machine(name, f"synthetic-{name}", store.now_text(), store.now_text(), hub=name == "alpha", capabilities=CAPS))
    daemon = machine.daemon()
    daemon.fleet.start(daemon)
    found = api.Server(daemon, daemon.loaded, ports=(0, 0))
    start_hub(found)
    yield found
    found.stop()
    daemon.fleet.stop()


def lease(state, machine="beta", ahead=None):
    """`REF` leased to `machine`, which reported `ahead` commits (None: it reported none) and claims it begun."""
    store.grant(state, REF, machine, TERM)
    if ahead is not None:
        store.touch_machine(state, machine, f"synthetic-{machine}", {"ahead": {REF: {"count": ahead, "at": "2026-12-01T10:00:00+00:00"}}})
    claims.register(state, machine, f"synthetic-{machine}", claims.Report(EPOCH, 1, ((REF, 0),)))


def move(server, target="gamma", seen=0, ref=REF):
    headers = {"host": f"127.0.0.1:{server.local_port}", "authorization": f"Bearer {server.token}"}
    body = json.dumps({"ref": ref, "machine": target, "ahead_seen": seen}).encode()
    status, _, content = api.route("local", "POST", "/api/task/move", {}, headers, body)
    return status, json.loads(content)


def queued(state, machine):
    return [(command.kind, command.args) for command in store.pending(state, machine)]


def holder(state):
    found = store.leases(state).get(REF)
    return None if found is None else found.machine


def test_the_target_starts_and_the_old_machine_is_released(machine, server):
    state = machine.state
    lease(state, "beta", ahead=2)
    status, body = move(server, "gamma", 2)
    granted = store.leases(state)[REF]
    assert (status, body) == (200, {"ok": True, "lease": {"machine": "gamma", "seq": granted.seq}})
    assert holder(state) == "gamma" and granted.id and granted.seq > 0
    assert queued(state, "beta") == [("release", {"reference": REF})]
    assert queued(state, "gamma") == [("start", {"reference": REF, "term": list(TERM), "lease": {"id": granted.id, "seq": granted.seq}})]
    assert claims.holders(state, REF) == {}
    assert claims.load(state)["released"] == {"beta": [REF]}


def test_an_offline_old_machine_is_released_when_it_returns_and_its_claim_makes_no_conflict(machine, server):
    state = machine.state
    lease(state, "beta", ahead=0)
    store.touch_machine(state, "beta", "synthetic-beta", {"last_seen": None})
    assert move(server, "gamma", 0)[0] == 200
    assert holder(state) == "gamma" and queued(state, "gamma")[0][0] == "start"
    assert queued(state, "beta") == [("release", {"reference": REF})]      # taken before any step, when it polls again
    # it returns and reports the claim it had: no adoption, no conflict
    claims.register(state, "beta", "synthetic-beta", claims.Report(EPOCH, 2, ((REF, 0),)))
    daemon = server.daemon
    lease_lifecycle.reconcile_machine(daemon, state, "beta", TERM)
    assert holder(state) == "gamma" and conflicts.all(state) == {}
    assert claims.load(state)["released"] == {"beta": [REF]}
    # a report that no longer holds it clears the mark
    claims.register(state, "beta", "synthetic-beta", claims.Report(EPOCH, 3, ()))
    assert claims.load(state)["released"] == {}


def test_a_reconciled_claim_of_the_old_machine_is_not_adopted(machine, server, monkeypatch):
    state = machine.state
    lease(state, "beta", ahead=0)
    move(server, "gamma", 0)
    claims.register(state, "beta", "synthetic-beta", claims.Report(EPOCH, 2, ((REF, 0),)))
    snapshot = channel.claims(server.daemon, state, "beta")      # the replica proves nothing here: say it proved the claim
    monkeypatch.setattr(channel, "claims", lambda *args: replace(snapshot, proven=frozenset({REF}), unverified=frozenset()))
    lease_lifecycle.reconcile_machine(server.daemon, state, "beta", TERM)
    assert holder(state) == "gamma" and conflicts.all(state) == {}


def test_an_open_write_of_the_old_generation_holds_the_targets_overlapping_write(machine, server):
    state = machine.state
    lease(state, "beta", ahead=0)
    old = store.generation(store.leases(state)[REF])

    def op(id, generation):
        return scopes.Op(id, REPOSITORY, "git", "commit", (scopes.REPOSITORY,), generation, "digest", {})
    assert isinstance(write_ledger.admit(state, op("old-write", old), REF), write_ledger.Granted)
    assert move(server, "gamma", 0)[0] == 200
    new = store.generation(store.leases(state)[REF])
    assert new != old
    assert isinstance(write_ledger.admit(state, op("new-write", new), REF), write_ledger.Held)
    write_ledger.settle(state, REPOSITORY, "old-write", "done", None)
    assert isinstance(write_ledger.admit(state, op("new-write", new), REF), write_ledger.Granted)


def test_the_unprotected_handles_of_the_old_machine_are_registered_as_legacy_operations(machine, server):
    state = machine.state
    lease(state, "beta", ahead=0)
    handle = {"reference": REF, "handle": "h1", "generation": list(store.generation(store.leases(state)[REF])), "stopped": False}
    stopped = {**handle, "handle": "h2", "stopped": True}
    report = claims.Report(EPOCH, 2, ((REF, 0),))
    claims.register(state, "beta", "synthetic-beta", report)
    reconcile.keep(state, "beta", report, {"asks": [], "incomplete": [], "handles": [handle, stopped]})
    assert move(server, "gamma", 0)[0] == 200
    assert [found.op.id for found in write_ledger.open_ops(state, REPOSITORY)] == [f"legacy:{REF}:h1"]
    assert write_ledger.holds(state, REPOSITORY) == []
    new = store.generation(store.leases(state)[REF])
    probe = scopes.Op("w", REPOSITORY, "git", "commit", (scopes.REPOSITORY,), new, "digest", {})
    assert isinstance(write_ledger.admit(state, probe, REF), write_ledger.Held)


def test_a_changed_ahead_count_is_refused_with_the_count(machine, server):
    state = machine.state
    lease(state, "beta", ahead=3)
    status, body = move(server, "gamma", 2)
    assert (status, body) == (409, {"error": "ahead changed", "ahead": 3, "as_of": "2026-12-01T10:00:00+00:00"})
    assert holder(state) == "beta" and queued(state, "beta") == [] and queued(state, "gamma") == []


def test_no_report_of_ahead_counts_as_none(machine, server):
    lease(machine.state, "beta")
    assert move(server, "gamma", 1) == (409, {"error": "ahead changed", "ahead": 0, "as_of": None})
    assert move(server, "gamma", 0)[0] == 200


def test_a_target_outside_the_set_is_refused(machine, server):
    machine.set('machines = ["alpha", "beta"]\n' + machine.hub.split("\n", 1)[1])
    server.daemon.reload(force=True)
    lease(machine.state, "beta", ahead=0)
    assert move(server, "gamma", 0) == (409, {"error": f"gamma may not run {REPOSITORY}"})
    assert holder(machine.state) == "beta"
    assert queued(machine.state, "beta") == [] and queued(machine.state, "gamma") == []


def test_a_failed_release_enqueue_voids_the_queued_start(machine, server, monkeypatch):
    lease(machine.state, "beta", ahead=0)
    real = store.enqueue

    def enqueue(state, to, kind, args):
        if kind == "release":
            raise OSError("synthetic")
        return real(state, to, kind, args)
    monkeypatch.setattr(store, "enqueue", enqueue)
    try:
        move(server, "gamma", 0)
    except OSError:
        pass
    assert holder(machine.state) == "beta"
    assert queued(machine.state, "beta") == [] and queued(machine.state, "gamma") == []


def test_an_unknown_reference_is_404_and_an_unleased_one_is_refused(machine, server):
    assert move(server, ref="other#1")[0] == 404
    assert move(server, ref=f"{REPOSITORY}#9")[0] == 404
    machine.tracker.add(1)
    server.daemon.poll()
    assert move(server)[0] == 409


def test_a_move_to_the_holder_is_refused(machine, server):
    lease(machine.state, "beta", ahead=0)
    assert move(server, "beta", 0)[0] == 409


def test_a_move_to_the_hub_steps_it_locally(machine, server):
    state = machine.state
    machine.tracker.add(1)
    server.daemon.poll()
    lease(state, "beta", ahead=0)
    assert move(server, "alpha", 0)[0] == 200
    assert holder(state) == "alpha" and queued(state, "alpha") == []
    assert queued(state, "beta") == [("release", {"reference": REF})]
    assert REF in server.daemon.woken


def test_two_concurrent_moves_one_wins(machine, server):
    state = machine.state
    lease(state, "beta", ahead=2)
    answers, barrier = {}, threading.Barrier(2)

    def run(target):
        barrier.wait()
        answers[target] = move(server, target, 2)[0]
    threads = [threading.Thread(target=run, args=(target,)) for target in ("gamma", "alpha")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(answers.values()) == [200, 409]
    assert holder(state) == next(target for target, status in answers.items() if status == 200)
    assert len([one for one in queued(state, "beta") if one[0] == "release"]) == 1


def test_moving_back_clears_the_mark_of_the_target(machine, server):
    state = machine.state
    lease(state, "beta", ahead=0)
    assert move(server, "gamma", 0)[0] == 200
    store.touch_machine(state, "gamma", "synthetic-gamma", {"ahead": {REF: {"count": 0, "at": "t"}}})
    assert move(server, "beta", 0)[0] == 200
    assert claims.load(state)["released"] == {"gamma": [REF]}


def test_the_cli_prints_the_count_and_moves_only_with_yes(machine, server, monkeypatch, capsys):
    state = machine.state
    lease(state, "beta", ahead=2)
    calls = []

    def ask(loaded, path, body=None, method=None):
        calls.append((path, body))
        if body is None:
            return {"ahead": {"count": 2, "as_of": "2026-12-01T10:00:00+00:00"}}
        return {"ok": True, "lease": {"machine": body["machine"], "seq": 7}}
    monkeypatch.setattr(api, "ask_local", ask)
    config = str(machine.machine)
    assert cli.main(["--config", config, "machine", "move", REF, "gamma"]) == 1
    assert [body for _, body in calls] == [None] and "2 commit" in capsys.readouterr().out
    assert cli.main(["--config", config, "machine", "move", REF, "gamma", "--yes"]) == 0
    assert calls[-1] == ("/api/task/move", {"ref": REF, "machine": "gamma", "ahead_seen": 2})


def test_a_task_page_names_the_commits_ahead_of_its_machine(machine, server):
    machine.tracker.add(1)
    lease(machine.state, "beta", ahead=2)
    headers = {"host": f"127.0.0.1:{server.local_port}", "authorization": f"Bearer {server.token}"}
    status, _, content = api.route("local", "GET", "/api/task", {"ref": REF}, headers, b"")
    assert status == 200 and json.loads(content)["ahead"] == {"count": 2, "as_of": "2026-12-01T10:00:00+00:00"}


def test_moving_a_task_away_from_the_hub_stops_its_local_run(machine, server, monkeypatch):
    from vataga.engine import inbox
    state, stopped = machine.state, []
    machine.tracker.add(1)
    server.daemon.poll()
    store.grant(state, REF, "alpha", TERM)
    monkeypatch.setattr(inbox, "stop_task", lambda engine, ref: stopped.append(ref.text()))
    assert move(server, "gamma", 0)[0] == 200
    assert holder(state) == "gamma" and stopped == [REF]
    assert queued(state, "alpha") == []


def test_a_failed_grant_after_the_drop_leaves_the_old_lease(machine, server, monkeypatch):
    from vataga.engine.fleet import admission
    from vataga.engine.fleet.ports import Hold
    lease(machine.state, "beta", ahead=0)
    monkeypatch.setattr(admission, "grant_if_clear", lambda *args: Hold("synthetic hold"))
    assert move(server, "gamma", 0) == (409, {"error": "synthetic hold"})
    assert holder(machine.state) == "beta" and queued(machine.state, "beta") == []
    assert claims.load(machine.state)["released"].get("beta", []) == []


def test_a_busy_step_lock_refuses_the_move_from_the_hub_and_keeps_the_lease(machine, server, monkeypatch):
    from vataga.engine import inbox
    state = machine.state
    machine.tracker.add(1)
    server.daemon.poll()
    store.grant(state, REF, "alpha", TERM)

    def busy(engine, ref):
        raise inbox.AnswerError("busy")
    monkeypatch.setattr(inbox, "stop_task", busy)
    status, body = move(server, "gamma", 0)
    assert status == 409 and "busy" in body["error"]
    assert holder(state) == "alpha" and queued(state, "gamma") == []


def test_a_failed_start_enqueue_leaves_the_old_lease(machine, server, monkeypatch):
    lease(machine.state, "beta", ahead=0)
    real = store.enqueue

    def enqueue(state, to, kind, args):
        if kind == "start":
            raise OSError("synthetic")
        return real(state, to, kind, args)
    monkeypatch.setattr(store, "enqueue", enqueue)
    try:
        move(server, "gamma", 0)
    except OSError:
        pass
    assert holder(machine.state) == "beta"
