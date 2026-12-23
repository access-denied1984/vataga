"""`spend`, `make_busy` and `note_reserve` over the store (ADR 0016 decisions 3 and 7)."""
import pytest

from vataga.intake.adapters.store import FactStore
from vataga.intake.application.budget import make_busy, note_reserve, room, spend
from vataga.intake.domain.budget import Budget, RateLimited

ACCOUNT = "github:api.github.com:tok"


@pytest.fixture
def store(tmp_path):
    found = FactStore(tmp_path / "core.db")
    yield found
    found.close()


def test_a_request_within_the_budget_is_spent(store):
    spend(store, ACCOUNT, Budget(2, 60), "read", 10.0)
    assert store.spent(ACCOUNT, 0.0) == [10.0]


def test_a_request_the_budget_has_no_room_for_is_refused_with_nothing_spent(store):
    budget = Budget(2, 60)
    spend(store, ACCOUNT, budget, "read", 10.0)
    spend(store, ACCOUNT, budget, "read", 20.0)
    with pytest.raises(RateLimited) as raised:
        spend(store, ACCOUNT, budget, "read", 30.0)
    assert (raised.value.source, raised.value.until) == ("github", 70.0)
    assert store.spent(ACCOUNT, 0.0) == [10.0, 20.0]


def test_an_account_with_no_budget_is_not_counted(store):
    spend(store, ACCOUNT, None, "read", 10.0)
    assert store.spent(ACCOUNT, 0.0) == []


def test_the_requests_past_the_window_are_forgotten(store):
    budget = Budget(1, 60)
    spend(store, ACCOUNT, budget, "read", 10.0)
    spend(store, ACCOUNT, budget, "read", 71.0)
    assert store.spent(ACCOUNT, 0.0) == [71.0]


def test_a_read_keeps_the_reserve_for_the_writes(store):
    budget = Budget(4, 60, writes_reserve=2)
    spend(store, ACCOUNT, budget, "read", 1.0)
    spend(store, ACCOUNT, budget, "read", 2.0)
    with pytest.raises(RateLimited):
        spend(store, ACCOUNT, budget, "read", 3.0)
    spend(store, ACCOUNT, budget, "write", 3.0)
    spend(store, ACCOUNT, budget, "write", 4.0)
    with pytest.raises(RateLimited):
        spend(store, ACCOUNT, budget, "write", 5.0)


def test_a_busy_account_refuses_every_request_even_a_write(store):
    make_busy(store, ACCOUNT, 100.0, 10.0)
    for kind in ("read", "write"):
        with pytest.raises(RateLimited) as raised:
            spend(store, ACCOUNT, Budget(5, 60), kind, 50.0)
        assert raised.value.until == 100.0
    assert store.spent(ACCOUNT, 0.0) == []


def test_a_busy_account_takes_requests_again_when_its_time_has_come(store):
    make_busy(store, ACCOUNT, 100.0, 10.0)
    spend(store, ACCOUNT, Budget(5, 60), "read", 100.0)
    assert store.spent(ACCOUNT, 0.0) == [100.0]


def test_a_busy_account_keeps_its_first_time_while_its_until_moves(store):
    make_busy(store, ACCOUNT, 100.0, 10.0)
    make_busy(store, ACCOUNT, 150.0, 50.0)
    found = store.busy(ACCOUNT)
    assert (found.since, found.until) == (10.0, 150.0)


def test_a_busy_that_is_over_starts_a_new_since(store):
    make_busy(store, ACCOUNT, 100.0, 10.0)
    make_busy(store, ACCOUNT, 300.0, 200.0)
    assert store.busy(ACCOUNT).since == 200.0


def test_below_the_reserve_github_reports_a_read_waits_for_the_reset_and_a_write_goes(store):
    note_reserve(store, ACCOUNT, 400, 700.0, 100.0)
    with pytest.raises(RateLimited) as raised:
        spend(store, ACCOUNT, Budget(100, 60), "read", 101.0, rate_reserve=500)
    assert raised.value.until == 700.0
    spend(store, ACCOUNT, Budget(100, 60), "write", 101.0, rate_reserve=500)


def test_a_reserve_whose_reset_has_passed_is_no_limit(store):
    note_reserve(store, ACCOUNT, 400, 700.0, 100.0)
    spend(store, ACCOUNT, Budget(100, 60), "read", 700.0, rate_reserve=500)


def test_room_says_when_a_request_may_go_and_spends_nothing(store):
    budget = Budget(1, 60)
    assert room(store, ACCOUNT, budget, "read", 10.0) == 0.0
    spend(store, ACCOUNT, budget, "read", 10.0)
    assert room(store, ACCOUNT, budget, "read", 20.0) == 70.0
    assert room(store, ACCOUNT, None, "read", 20.0) == 0.0
    assert store.spent(ACCOUNT, 0.0) == [10.0]


def test_the_account_is_busy_for_the_reads_that_would_follow(store):
    make_busy(store, ACCOUNT, 100.0, 10.0)
    assert room(store, ACCOUNT, None, "read", 20.0) == 100.0
