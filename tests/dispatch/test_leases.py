"""The use cases of the leases over a real store (`vataga/dispatch/adapters/store.py`)."""
import threading

import pytest

from vataga.dispatch.adapters.store import Store
from vataga.dispatch.application.leases import renew_leases, take_ready
from vataga.dispatch.domain.lease import Executor, Lost, Ready

ALPHA, BETA = Executor("alpha", 1), Executor("beta", 1)
NONE = (0, "", 0)
TTL = 120


@pytest.fixture
def store(tmp_path):
    found = Store(tmp_path / "core.db", ttl=TTL)
    yield found
    found.close()


def ready(store, number, repository="app", due=0.0):
    store.add_ready(Ready(f"{repository}#{number}", repository, "hook", due, due))


def test_a_ready_task_is_leased_and_no_longer_ready(store):
    ready(store, 1)
    [lease] = take_ready(store, ALPHA, {"app": 1}, 10.0)
    assert (lease.reference, lease.executor, lease.generation, lease.until) == ("app#1", ALPHA, NONE, 130.0)
    assert store.lease("app#1") == lease and store.ready() == []


def test_only_the_free_slots_of_a_repository_are_taken_in_the_order_of_due(store):
    ready(store, 1, due=5.0)
    ready(store, 2, due=1.0)
    ready(store, 3, repository="other")
    got = take_ready(store, ALPHA, {"app": 1}, 10.0)
    assert [lease.reference for lease in got] == ["app#2"]
    assert [item.reference for item in store.ready()] == ["other#3", "app#1"]


def test_a_task_not_yet_due_is_not_taken(store):
    ready(store, 1, due=50.0)
    assert take_ready(store, ALPHA, {"app": 1}, 10.0) == []


def test_two_executors_that_ask_at_once_never_hold_one_task(store, tmp_path):
    ready(store, 1)
    other = Store(tmp_path / "core.db", ttl=TTL)
    results, barrier = {}, threading.Barrier(2)

    def ask(name, executor, using):
        barrier.wait()
        results[name] = take_ready(using, executor, {"app": 1}, 10.0)

    threads = [threading.Thread(target=ask, args=("alpha", ALPHA, store)), threading.Thread(target=ask, args=("beta", BETA, other))]
    [thread.start() for thread in threads]
    [thread.join(5) for thread in threads]
    other.close()
    assert sorted(len(found) for found in results.values()) == [0, 1]
    assert len(store.leases()) == 1


def test_a_task_under_a_live_lease_of_another_is_left_ready(store):
    ready(store, 1)
    take_ready(store, ALPHA, {"app": 1}, 10.0)
    ready(store, 1)
    assert take_ready(store, BETA, {"app": 1}, 20.0) == []
    assert [item.reference for item in store.ready()] == ["app#1"]


def test_a_lease_that_expired_is_taken_by_another(store):
    ready(store, 1)
    take_ready(store, ALPHA, {"app": 1}, 10.0)
    ready(store, 1)
    [lease] = take_ready(store, BETA, {"app": 1}, 130.0)
    assert lease.executor == BETA and store.lease("app#1") == lease


def test_the_generation_of_a_grant_comes_from_the_store_source(tmp_path):
    store = Store(tmp_path / "core.db", ttl=TTL, generation=lambda reference: (2, "alpha", 9))
    ready(store, 1)
    [lease] = take_ready(store, ALPHA, {"app": 1}, 10.0)
    store.close()
    assert lease.generation == (2, "alpha", 9)


def test_a_renewal_moves_until_by_the_ttl(store):
    ready(store, 1)
    take_ready(store, ALPHA, {"app": 1}, 0.0)
    assert renew_leases(store, ALPHA, [("app#1", NONE)], lambda reference: NONE, 40.0) == []
    assert store.lease("app#1").until == 160.0


def test_a_renewal_of_another_generation_is_lost_and_changes_nothing(store):
    store.add_ready(Ready("app#1", "app", "hook", 0.0, 0.0))
    take_ready(store, ALPHA, {"app": 1}, 0.0)
    before = store.lease("app#1")
    lost = renew_leases(store, BETA, [("app#1", (1, "alpha", 4))], lambda reference: NONE, 40.0)
    assert lost == [Lost("app#1", ALPHA)] and store.lease("app#1") == before


def test_a_renewal_of_a_lease_the_store_lacks_puts_it_back_when_newest(store):
    newest = lambda reference: (1, "alpha", 5)     # noqa: E731
    assert renew_leases(store, BETA, [("app#1", (1, "alpha", 5))], newest, 40.0) == []
    assert store.lease("app#1").executor == BETA
    assert renew_leases(store, BETA, [("app#2", (1, "alpha", 4))], newest, 40.0) == [Lost("app#2", None)]
    assert store.lease("app#2") is None


def test_the_epoch_is_taken_above_the_store_and_the_file(store, tmp_path):
    file = tmp_path / "core" / "epoch"
    assert store.take_epoch("alpha", file) == 1 and file.read_text().strip() == "1"
    assert store.take_epoch("alpha", file) == 2
    file.write_text("9\n")                          # the store was made again: the file is the memory
    fresh = Store(tmp_path / "other.db", ttl=TTL)
    assert fresh.take_epoch("alpha", file) == 10 and file.read_text().strip() == "10"
    fresh.close()


def test_a_started_again_core_takes_back_the_leases_of_its_machine(store):
    ready(store, 1)
    ready(store, 2)
    take_ready(store, Executor("alpha", 7), {"app": 2}, 0.0)
    held = [(lease.reference, lease.generation) for lease in store.leases() if lease.executor.machine == "alpha"]
    assert renew_leases(store, Executor("alpha", 8), held, lambda reference: NONE, 5.0) == []
    assert {(lease.reference, lease.executor) for lease in store.leases()} == {("app#1", Executor("alpha", 8)), ("app#2", Executor("alpha", 8))}


def test_meta_keeps_a_value(store):
    assert store.meta("grants_after") is None
    store.set_meta("grants_after", "12.5")
    assert store.meta("grants_after") == "12.5"
