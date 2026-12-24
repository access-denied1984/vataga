"""The owner's answers, wakes and stops reach a runner's task of a pulled repository through the hub's store (ADR 0015 decisions 2 and 9)."""
import json
from types import SimpleNamespace

import pytest

from tests.dispatch.hub_world import HubWorld
from vataga.dispatch.adapters import front, hub as leasing
from vataga.engine.fleet import channel, hub as fleet_hub, runner, store as fleet_store
from vataga.engine.journal import Journal

ASKED = {"asked": "review", "options": {}, "head": None, "source": "engine"}
ANSWERED = {"step": "review", "result": "retry", "head": None, "source": "owner"}


@pytest.fixture
def hub(tmp_path):
    found = HubWorld(tmp_path / "hub", on='["beta"]')
    found.polled()
    yield found
    found.close()


def lines(*entries):
    return [json.dumps(entry) + "\n" for entry in entries]


def replicated(hub, *entries, offset=0, name="1"):
    """A poll of beta that carries `entries` of the journal of a task."""
    body = {"journal": [{"repository": "app", "name": name, "offset": offset, "lines": lines(*entries)}]}
    return channel.answer(hub.state, hub.loaded, fleet_store.machines(hub.state)["beta"], body, fleet_hub_moment(), None)


def fleet_hub_moment():
    return channel.moment()


def ready(hub):
    with hub.opened() as store:
        return [(item.reference, item.reason) for item in store.ready()]


def test_an_owners_entry_of_a_replicated_journal_makes_the_task_ready_at_the_hub(hub):
    replicated(hub, ASKED, ANSWERED)
    assert ready(hub) == [("app#1", "answered")]


@pytest.mark.parametrize("entries, name", [([ASKED], "1"), ([ANSWERED], "0")])
def test_other_entries_and_notices_make_no_task_ready(hub, entries, name):
    replicated(hub, *entries, name=name)
    assert ready(hub) == []


def test_lines_the_replica_did_not_take_make_no_task_ready(hub):
    replicated(hub, ANSWERED, offset=999)
    assert ready(hub) == []


def held_by_beta(hub):
    core = hub.start_core()
    hub.now += hub.ttl + 1
    hub.ready(1)
    assert hub.take()[1]["leases"]
    return core


@pytest.mark.parametrize("kind", ["answered", "stop"])
def test_an_event_of_a_task_a_runner_holds_is_sent_to_it_as_a_wake(hub, kind):
    core = held_by_beta(hub)
    front.tell(hub.state, hub.loaded, kind, "app#1")
    core.read_events(hub.now)
    assert [(c.kind, c.args["reference"]) for c in fleet_store.pending(hub.state, "beta")] == [("wake", "app#1")]


def test_the_holder_of_a_pulled_task_is_the_machine_of_its_lease(hub):
    held_by_beta(hub)
    assert leasing.holder(hub.state, hub.loaded, "app#1") == "beta"
    found = fleet_hub.Hub(hub.loaded, hub.state, hub.machine)
    assert found.holder("app#1") == "beta" and not found.here("app#1")
    assert leasing.holder(hub.state, hub.loaded, "app#2") is None


def test_a_wake_from_the_hub_of_a_pulled_task_is_an_event_of_the_runners_core(hub):
    daemon = SimpleNamespace(known={}, state=hub.state, loaded=hub.loaded)
    assert runner.handle_wake(daemon, {"reference": "app#1", "why": "answered"}) == ("ok", {})
    assert ready(hub) == [("app#1", "answered")]


def test_the_hub_continues_a_runners_task_from_its_replica_and_keeps_the_answer(hub):
    replicated(hub, ASKED, ANSWERED)
    leasing.adopt_journal(hub.state, "app", "1")
    assert Journal("app", 1, hub.state).read() == [ASKED, ANSWERED]


def test_a_journal_that_went_its_own_way_is_not_overwritten(hub):
    own = {"step": "work", "result": "done", "source": "engine"}
    Journal("app", 1, hub.state).path.parent.mkdir(parents=True, exist_ok=True)
    Journal("app", 1, hub.state).path.write_text(lines(own)[0])
    replicated(hub, ASKED, ANSWERED)
    leasing.adopt_journal(hub.state, "app", "1")
    assert Journal("app", 1, hub.state).read() == [own]


def test_the_hubs_core_adopts_the_replica_before_it_steps_the_task(tmp_path):
    found = HubWorld(tmp_path / "both")
    try:
        core = found.start_core()
        found.now += found.ttl + 1
        found.polled(slots_free=0)
        replicated(found, ASKED, ANSWERED)
        core.dispatch(found.now)
        assert found.leases()["app#1"].executor.machine == "alpha"
        assert Journal("app", 1, found.state).read()[:2] == [ASKED, ANSWERED]
    finally:
        found.close()
