"""The hub machine places its own tasks through admission: one local candidate, a lease before the step."""
from types import SimpleNamespace

import pytest

from tests.engine.test_daemon import Machine, REPOSITORY
from vataga.engine import fleet
from vataga.engine.fleet import claims, replica, store
from vataga.engine.fleet.hub import Hub
from vataga.engine.fleet.ports import Elsewhere, Here, Hold

REF = f"{REPOSITORY}#1"
HUB = '[machine]\nname = "alpha"\n[hub]\nport = 5\n[queue]\nparallel = 1\n'


@pytest.fixture
def machine(tmp_path, monkeypatch):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    return Machine(tmp_path, HUB)


def known(machine):
    """A daemon that has read the queued task 1 and not stepped it."""
    machine.tracker.add(1)
    found = machine.daemon()
    found.poll()
    return found


def claim(state, reference, name="beta"):
    store.save_machine(state, store.Machine(name, "synthetic", store.now_text(), None))
    claims.register(state, name, "synthetic", claims.Legacy(frozenset({reference})))


def holder(machine):
    lease = store.leases(machine.state).get(REF)
    return None if lease is None else lease.machine


@pytest.mark.parametrize("url, port, kind", [("", 0, "solo"), ("", 5, "hub"), ("https://hub.example", 0, "runner"),
                                             ("https://hub.example", 5, "runner")])
def test_kind_of_a_machine(url, port, kind):
    loaded = SimpleNamespace(value={"hub.url": url, "hub.port": port}.get)
    assert fleet.kind(loaded) == kind


def test_a_queued_task_is_leased_to_the_hub_and_stepped(machine):
    machine.tracker.add(1)
    found = machine.daemon()
    assert isinstance(found.fleet, Hub)
    found.tick()
    assert machine.calls == [1] and holder(machine) == "alpha"
    assert store.leases(machine.state)[REF].term == (1, "alpha")


def test_a_task_claimed_by_a_runner_is_held(machine):
    claim(machine.state, REF)
    found = known(machine)
    assert found.fleet.place(found, REF, False, 1) == Hold("claimed by beta")
    found.tick()
    assert machine.calls == [] and holder(machine) is None


def test_no_free_slot_holds_and_grants_nothing(machine):
    found = known(machine)
    placed = found.fleet.place(found, REF, False, 0)
    assert isinstance(placed, Hold) and "alpha no free slot" in placed.reason
    assert holder(machine) is None


def test_a_workflow_that_takes_no_slot_is_placed_with_none_free(machine, monkeypatch):
    found = known(machine)
    monkeypatch.setattr(found, "takes_slot", lambda reference: False)
    assert found.fleet.place(found, REF, False, 0) == Here()


def test_a_repository_the_hub_may_not_run_is_held(machine):
    machine.set('machines = ["beta"]\n' + HUB)        # still inside the repository's table
    found = known(machine)
    assert found.fleet.place(found, REF, False, 1) == Hold(f"no machine on for {REPOSITORY}: beta offline")


def test_a_role_without_a_model_is_held(machine, monkeypatch):
    from vataga.engine import providers
    found = known(machine)
    monkeypatch.setattr(providers, "plan", lambda *a, **kw: type("Edited", (), {"models": []})())
    placed = found.fleet.place(found, REF, False, 1)
    assert isinstance(placed, Hold) and "alpha no model for role" in placed.reason


def test_a_lease_decides_before_the_slots(machine):
    found = known(machine)
    store.grant(machine.state, REF, "alpha", (1, "alpha"))
    assert found.fleet.place(found, REF, True, 0) == Here()
    store.drop_lease(machine.state, REF)
    store.grant(machine.state, REF, "beta", (1, "alpha"))
    assert found.fleet.place(found, REF, True, 1) == Hold("on beta")


def test_here_and_root_follow_the_lease(machine):
    hub = machine.daemon().fleet
    assert hub.here(REF) and hub.root_of(REF) is None
    store.grant(machine.state, REF, "alpha", (1, "alpha"))
    assert hub.here(REF) and hub.root_of(REF) is None
    store.drop_lease(machine.state, REF)
    store.grant(machine.state, REF, "beta", (1, "alpha"))
    assert not hub.here(REF) and hub.root_of(REF) == replica.root_of(machine.state, "beta")


def test_the_hub_discovers_and_notifies_and_cannot_send(machine):
    found = machine.daemon()
    assert found.fleet.discovers(REPOSITORY) and found.fleet.notifies()
    with pytest.raises(AssertionError):
        found.fleet.send(found, REF, Elsewhere("beta"))


def test_start_makes_its_row_and_term_and_adopts_the_begun_journals(machine):
    machine.journal(1).append({"started": "worker", "handle": "a", "source": "engine"})
    found = machine.daemon()
    found.fleet.start(found)
    assert store.machines(machine.state)["alpha"].hub
    assert store.term(machine.state) == (1, "alpha")
    assert holder(machine) == "alpha"


def test_start_keeps_the_term_it_finds(machine):
    store.set_term(machine.state, 4, "gamma", "https://gamma.example")
    found = machine.daemon()
    found.fleet.start(found)
    assert store.term(machine.state) == (4, "gamma")


def test_tick_reconciles(machine, monkeypatch):
    from vataga.engine.fleet import lease_lifecycle
    seen = []
    monkeypatch.setattr(lease_lifecycle, "reconcile", lambda *a: seen.append(a[1:]))
    found = machine.daemon()
    found.fleet.tick(found)
    assert seen == [(machine.state, "alpha", (1, "alpha"))]


def test_unreadable_claims_grant_nothing_and_stop_nothing_else(machine):
    """A leased task goes on; a new one is held; neither the start nor the tick fails."""
    machine.journal(2).append({"started": "worker", "handle": "a", "source": "engine"})
    store.folder(machine.state).mkdir(parents=True)
    (store.folder(machine.state) / claims.NAME).write_text("{")
    found = known(machine)
    found.log = (logs := []).append
    found.fleet.start(found)
    found.fleet.tick(found)
    placed = found.fleet.place(found, REF, False, 1)
    assert isinstance(placed, Hold) and "claims.json cannot be read" in placed.reason
    assert any("claims.json cannot be read" in line for line in logs)
    store.grant(machine.state, REF, "alpha", (1, "alpha"))
    assert found.fleet.place(found, REF, True, 1) == Here()
