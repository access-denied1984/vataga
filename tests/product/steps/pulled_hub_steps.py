"""Steps of the `@task-1297` scenarios of `product/dispatch/lease.feature`: the hub's core and its routes over one state (`HubWorld`)."""
import pytest
from pytest_bdd import given, parsers, then, when

from tests.dispatch.hub_world import HubWorld


@pytest.fixture
def pulled_hub(scene):
    found = HubWorld(scene.tmp)
    yield found
    found.close()


def lease_row(generation):
    return {"reference": "app#1", "generation": list(generation)}


@given("the hub alpha and the runner beta are on for the repository")
def _on(pulled_hub):
    pulled_hub.core = pulled_hub.start_core()
    pulled_hub.now += pulled_hub.ttl + 1        # past the wait of a store made just now


@given("the hub and the runner beta are on for a pulled repository that prefers beta")
def _prefers(pulled_hub):
    pulled_hub.prefer(["beta"])
    pulled_hub.core = pulled_hub.start_core()
    pulled_hub.now += pulled_hub.ttl + 1
    pulled_hub.polled()


@given("beta has a free slot")
def _free(pulled_hub):
    pulled_hub.polled(slots_free=1)


@given("beta has no free slot")
def _busy(pulled_hub):
    pulled_hub.polled(slots_free=0)


@given("beta cannot reach the hub")
def _unreachable(pulled_hub):
    pulled_hub.polled(ago=10 ** 6)


@when("a task of the repository is queued and the hub's executor asks for work first")
@when("a task of the repository is queued and the hub's executor asks for work")
def _hub_asks(pulled_hub):
    pulled_hub.ready(1)
    pulled_hub.core.dispatch(pulled_hub.now)


@then("the hub's executor is given nothing")
def _nothing(pulled_hub):
    assert pulled_hub.core.flights == {} and pulled_hub.leases() == {}


@then("beta takes the task under a lease when it asks")
def _beta_takes(pulled_hub):
    assert [row["reference"] for row in pulled_hub.take()[1]["leases"]] == ["app#1"]
    assert pulled_hub.leases()["app#1"].executor.machine == "beta"


@then("the hub's executor takes the task under a lease")
def _hub_takes(pulled_hub):
    assert pulled_hub.leases()["app#1"].executor.machine == "alpha"


@given("tasks 1 and 2 are ready")
def _two_ready(pulled_hub):
    pulled_hub.ready(1)
    pulled_hub.ready(2)


@when("alpha and beta each have one free slot")
def _each_takes(pulled_hub):
    pulled_hub.core.dispatch(pulled_hub.now)
    assert pulled_hub.take("beta", slots=1)[0] == 200


@then("each of them holds one lease")
def _each_holds(pulled_hub):
    assert sorted(lease.executor.machine for lease in pulled_hub.leases().values()) == ["alpha", "beta"]


@then("the leases are rows of the hub's store with the executors alpha and beta")
def _rows(pulled_hub):
    found = pulled_hub.leases()
    assert sorted(found) == ["app#1", "app#2"]
    assert {lease.executor.machine for lease in found.values()} == {"alpha", "beta"}


@given(parsers.parse('the runner beta holds the lease of task 1 with the generation ({term:d}, "{name}", {seq:d})'))
def _beta_holds(pulled_hub, term, name, seq):
    pulled_hub.generation = (term, name, seq)
    pulled_hub.next_seq(seq)
    pulled_hub.ready(1)
    assert pulled_hub.take()[1]["leases"][0]["generation"] == [term, name, seq]


@given("the store of the hub alpha is removed and a new core starts on alpha")
def _removed(pulled_hub):
    pulled_hub.remove_store()
    pulled_hub.core = pulled_hub.start_core()


@when("task 1 is ready on alpha within the lease's ttl")
def _ready_within(pulled_hub):
    pulled_hub.now += pulled_hub.ttl / 2
    pulled_hub.ready(1)
    pulled_hub.core.dispatch(pulled_hub.now)


@then("beta holds the lease of task 1")
def _beta_still(pulled_hub):
    held = pulled_hub.leases()["app#1"]
    assert held.executor.machine == "beta" and held.generation == pulled_hub.generation


@then("alpha took no lease of task 1")
def _alpha_none(pulled_hub):
    assert pulled_hub.core.flights == {}
