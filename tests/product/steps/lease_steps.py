"""Steps of the `@task-1290` scenarios of `product/dispatch/lease.feature`.

The real store and the use cases of `vataga/dispatch` over a folder of the scene; the clock is a number the steps move.
"""
import threading
from types import SimpleNamespace

import pytest
from pytest_bdd import given, parsers, then, when

from vataga import shipped
from vataga.dispatch.adapters.store import NO_GENERATION, Store
from vataga.dispatch.application.leases import renew_leases, take_ready
from vataga.dispatch.domain.lease import Executor, Lost, Ready
from vataga.engine import settings

REPOSITORY = "app"
GENERATION = r'\((?P<term>\d+), "(?P<name>\w+)", (?P<seq>\d+)\)'


def ref(number):
    return f"{REPOSITORY}#{number}"


@pytest.fixture
def lease_world(scene):
    """The world of the lease scenarios: the store, the clock and what the steps noted."""
    scene.tmp.mkdir(parents=True, exist_ok=True)
    (scene.tmp / "machine.toml").write_text("")
    ttl = settings.load(None, scene.tmp / "machine.toml", shipped=shipped.DIR).value("lease.ttl")
    found = SimpleNamespace(ttl=ttl, now=1000.0, results={}, lost=[], given=[], generations={}, epoch_file=scene.tmp / "core" / "epoch")
    found.store = Store(scene.tmp / "core" / "core.db", ttl=ttl, generation=lambda reference: found.generations.get(reference, NO_GENERATION))
    yield found
    found.store.close()


def make_ready(lease, number):
    lease.store.add_ready(Ready(ref(number), REPOSITORY, "hook", lease.now, lease.now))


def ask(lease, name, epoch=1):
    return take_ready(lease.store, Executor(name, epoch), {REPOSITORY: 1}, lease.now)


@given(parsers.re(r"task (?P<number>\d+) is ready"))
def _ready(lease_world, number):
    make_ready(lease_world, int(number))


@when("the executors alpha and beta ask for work at once")
def _ask_at_once(lease_world):
    lease, barrier = lease_world, threading.Barrier(2)

    def run(name):
        barrier.wait()
        lease.results[name] = ask(lease, name)

    threads = [threading.Thread(target=run, args=(name,)) for name in ("alpha", "beta")]
    [thread.start() for thread in threads]
    [thread.join(10) for thread in threads]


@then("one of them holds the lease of task 1")
def _one_holds(lease_world):
    lease = lease_world
    holders = [name for name, got in lease.results.items() if [item.reference for item in got] == [ref(1)]]
    assert len(holders) == 1
    assert lease.store.lease(ref(1)).executor.machine == holders[0]


@then("the other was given nothing for task 1")
def _other_nothing(lease_world):
    lease = lease_world
    assert sorted(len(got) for got in lease.results.values()) == [0, 1]


@then("the store holds one lease of task 1")
def _one_lease(lease_world):
    assert [item.reference for item in lease_world.store.leases()] == [ref(1)]


# ---- a renewal keeps the lease

@given("alpha holds the lease of task 1 and its worker runs")
def _holds_and_runs(lease_world):
    lease = lease_world
    make_ready(lease, 1)
    assert [item.reference for item in ask(lease, "alpha")] == [ref(1)]


@when("three times the lease's ttl pass")
def _ttl_passes(lease_world):
    """Alpha renews every third of the ttl; between its renewals the task is ready again and beta asks."""
    lease = lease_world
    alpha = Executor("alpha", 1)
    for _ in range(9):
        lease.now += lease.ttl / 3
        assert renew_leases(lease.store, alpha, [(ref(1), NO_GENERATION)], lambda reference: NO_GENERATION, lease.now) == []
        make_ready(lease, 1)
        lease.given += ask(lease, "beta")


@then("alpha still holds the lease of task 1")
def _alpha_still_holds(lease_world):
    lease = lease_world
    held = lease.store.lease(ref(1))
    assert held.executor.machine == "alpha" and held.until > lease.now


@then("no other executor was given task 1")
def _nobody_else(lease_world):
    assert lease_world.given == []


# ---- a core started again

def core_holds(lease_world, epoch):
    lease = lease_world
    lease.epoch_file.parent.mkdir(parents=True, exist_ok=True)
    lease.epoch_file.write_text(f"{int(epoch) - 1}\n")
    assert lease.store.take_epoch("alpha", lease.epoch_file) == int(epoch)
    make_ready(lease, 1)
    make_ready(lease, 2)
    got = take_ready(lease.store, Executor("alpha", int(epoch)), {REPOSITORY: 2}, lease.now)
    assert sorted(item.reference for item in got) == [ref(1), ref(2)]
    lease.since = {item.reference: item.since for item in got}


@given(parsers.re(r"the core of alpha holds the leases of tasks 1 and 2 under its epoch (?P<epoch>\d+)"))
def _core_holds(lease_world, epoch):
    core_holds(lease_world, epoch)


@when(parsers.re(r"the core of alpha is killed and started again under its epoch (?P<epoch>\d+)"))
def _core_again(lease_world, epoch):
    lease = lease_world
    lease.now += 1                    # the machine was away a moment, far less than the ttl
    assert lease.store.take_epoch("alpha", lease.epoch_file) == int(epoch)
    held = [(item.reference, item.generation) for item in lease.store.leases() if item.executor.machine == "alpha"]
    lease.lost = renew_leases(lease.store, Executor("alpha", int(epoch)), held, lambda reference: NO_GENERATION, lease.now)


@then(parsers.re(r"it holds the leases of tasks 1 and 2 at once, under its epoch (?P<epoch>\d+)"))
def _holds_under(lease_world, epoch):
    lease = lease_world
    assert lease.lost == []
    assert {(item.reference, item.executor) for item in lease.store.leases()} == {(ref(1), Executor("alpha", int(epoch))), (ref(2), Executor("alpha", int(epoch)))}


@then("the leases of tasks 1 and 2 did not expire meanwhile")
def _did_not_expire(lease_world):
    lease = lease_world
    assert {item.reference: item.since for item in lease.store.leases()} == lease.since      # never granted again
    assert all(item.until > lease.now for item in lease.store.leases())


# ---- a renewal of another generation

@given(parsers.re(rf"alpha holds the lease of task 1 with the generation {GENERATION}"))
def _holds_with_generation(lease_world, term, name, seq):
    found = (int(term), name, int(seq))
    lease = lease_world
    lease.generations[ref(1)] = found
    make_ready(lease, 1)
    assert ask(lease, "alpha")[0].generation == found


@when(parsers.re(rf"beta renews task 1 with the generation {GENERATION}"))
def _beta_renews(request, term, name, seq):
    sent = (int(term), name, int(seq))
    if request.node.get_closest_marker("task-1297"):        # the same words over the hub's routes (`pulled_hub_steps`)
        assert request.getfixturevalue("pulled_hub").renew([{"reference": ref(1), "generation": list(sent)}])[0] == 200
        return
    lease = request.getfixturevalue("lease_world")
    lease.lost = renew_leases(lease.store, Executor("beta", 1), [(ref(1), sent)], lambda reference: lease.store.generation(reference), lease.now)


@then("beta is told it lost task 1")
def _told_lost(lease_world):
    assert [item.reference for item in lease_world.lost] == [ref(1)] and isinstance(lease_world.lost[0], Lost)
