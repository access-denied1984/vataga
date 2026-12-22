"""The rules of a lease (`docs/adr/0015-work-is-pulled-under-a-lease.md` decision 8)."""
from vataga.dispatch.domain.lease import Busy, Executor, Lease, Lost, Taken, renew, take

ALPHA7, ALPHA8, BETA = Executor("alpha", 7), Executor("alpha", 8), Executor("beta", 1)
G5, G4 = (1, "alpha", 5), (1, "alpha", 4)
TTL = 120


def held(executor=ALPHA7, generation=G5, until=1000.0):
    return Lease("app#1", executor, generation, 900.0, until)


def test_a_task_nobody_holds_is_taken_for_the_ttl():
    got = take("app#1", None, BETA, 100.0, TTL, G5)
    assert got == Taken(Lease("app#1", BETA, G5, 100.0, 220.0))


def test_a_live_lease_of_another_machine_is_busy():
    assert take("app#1", held(), BETA, 999.0, TTL, G5) == Busy(ALPHA7)


def test_a_live_lease_of_the_same_executor_is_busy():
    assert take("app#1", held(), ALPHA7, 999.0, TTL, G5) == Busy(ALPHA7)


def test_an_expired_lease_is_taken_by_another_machine():
    got = take("app#1", held(), BETA, 1000.0, TTL, (1, "alpha", 6))
    assert got == Taken(Lease("app#1", BETA, (1, "alpha", 6), 1000.0, 1120.0))


def test_a_live_lease_of_the_machines_earlier_epoch_is_taken_at_once():
    got = take("app#1", held(), ALPHA8, 500.0, TTL, G5)
    assert isinstance(got, Taken) and got.lease.executor == ALPHA8


def test_a_live_lease_of_a_later_epoch_of_the_machine_is_busy():
    assert take("app#1", held(ALPHA8), ALPHA7, 500.0, TTL, G5) == Busy(ALPHA8)


def test_the_holder_renews_with_its_generation():
    got = renew("app#1", held(), ALPHA7, G5, 600.0, TTL, G5)
    assert got == Taken(Lease("app#1", ALPHA7, G5, 900.0, 720.0))


def test_a_renewal_of_another_generation_is_lost():
    assert renew("app#1", held(), BETA, G4, 600.0, TTL, G5) == Lost("app#1", ALPHA7)


def test_a_renewal_of_another_machine_with_the_holders_generation_is_lost():
    assert renew("app#1", held(), BETA, G5, 600.0, TTL, G5) == Lost("app#1", ALPHA7)


def test_the_holder_with_another_generation_is_lost():
    assert renew("app#1", held(), ALPHA7, G4, 600.0, TTL, G5) == Lost("app#1", ALPHA7)


def test_a_restarted_machine_renews_the_lease_of_its_earlier_epoch_under_its_own():
    got = renew("app#1", held(), ALPHA8, G5, 600.0, TTL, G5)
    assert got == Taken(Lease("app#1", ALPHA8, G5, 900.0, 720.0))


def test_an_earlier_epoch_cannot_renew_the_lease_of_a_later_one():
    assert renew("app#1", held(ALPHA8), ALPHA7, G5, 600.0, TTL, G5) == Lost("app#1", ALPHA8)


def test_an_expired_lease_nobody_took_is_renewed_by_its_holder():
    assert isinstance(renew("app#1", held(), ALPHA7, G5, 1500.0, TTL, G5), Taken)


def test_a_lease_the_store_lacks_is_put_back_when_its_generation_is_the_newest():
    got = renew("app#1", None, BETA, G5, 600.0, TTL, G5)
    assert got == Taken(Lease("app#1", BETA, G5, 600.0, 720.0))


def test_a_lease_the_store_lacks_is_lost_when_a_newer_generation_exists():
    assert renew("app#1", None, BETA, G4, 600.0, TTL, G5) == Lost("app#1", None)
