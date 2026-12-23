"""`Account`: the meter of a transport and what a source's refusal and answers make of the account (ADR 0016 decisions 3 and 7)."""
import pytest

from vataga.engine.writes import context
from vataga.intake.adapters.account import Account
from vataga.intake.adapters.store import FactStore
from vataga.intake.application.budget import make_busy
from vataga.intake.domain.budget import Budget, RateLimited

NAME = "github:api.github.com:tok"


@pytest.fixture
def store(tmp_path):
    found = FactStore(tmp_path / "core.db")
    yield found
    found.close()


def account(store, budget=Budget(10, 60, 4), now=100.0, reserve=0, metered=True):
    return Account(store, NAME, budget=lambda: budget, rate_reserve=lambda: reserve, clock=lambda: now, metered=metered)


def test_a_request_is_spent_as_a_read_outside_a_gated_call(store):
    meter = account(store, Budget(5, 60, 4))
    meter("GET", False)
    with pytest.raises(RateLimited):
        meter("GET", False)         # one request left and four are kept for writes
    assert store.spent(NAME, 0.0) == [100.0]


def test_a_request_inside_a_gated_call_is_spent_as_a_write_whatever_its_method(store):
    meter = account(store, Budget(5, 60, 4))
    meter("GET", False)
    with context.calling():
        meter("GET", True)
        assert context.writing()
    assert store.spent(NAME, 0.0) == [100.0, 100.0]


def test_the_requests_of_a_gated_call_that_change_something_are_counted(store):
    meter = account(store)
    with context.calling():
        meter("GET", False)
        meter("POST", True)         # a GraphQL query
        assert context.call_changes() == 0
        meter("PATCH", False)
        meter("POST", False)
        assert context.call_changes() == 2          # counted as they go: an answer that never comes may still have written


def test_a_changing_request_the_source_refused_is_taken_back(store):
    meter = account(store)
    with context.calling():
        meter("PATCH", False)
        meter("POST", False)
        meter.unchanged("POST", False)
        assert context.call_changes() == 1
        meter("GET", False)
        meter.unchanged("GET", False)               # a read was never counted
        meter("POST", True)
        meter.unchanged("POST", True)
        assert context.call_changes() == 1


def test_a_request_the_meter_refused_is_not_counted_as_a_change(store):
    meter = account(store, Budget(1, 60))
    with context.calling():
        meter("GET", False)
        with pytest.raises(RateLimited):
            meter("PATCH", False)
        assert context.call_changes() == 0


def test_the_answer_headers_of_github_are_kept_as_the_reserve(store):
    account(store).seen(200, {"x-ratelimit-remaining": "400", "x-ratelimit-reset": "700"})
    found = store.reserve(NAME)
    assert (found.remaining, found.reset, found.at) == (400, 700.0, 100.0)


def test_an_answer_with_no_such_headers_changes_nothing(store):
    account(store).seen(200, {})
    assert store.reserve(NAME) is None


def test_under_the_reserve_github_reports_a_read_is_refused_until_the_reset_and_a_write_goes(store):
    account(store).seen(200, {"x-ratelimit-remaining": "400", "x-ratelimit-reset": "700"})
    meter = account(store, now=101.0, reserve=500)
    with pytest.raises(RateLimited) as raised:
        meter("GET", False)
    assert raised.value.until == 700.0
    with context.calling():
        meter("PUT", False)


def test_a_successful_answer_after_the_busy_ended_clears_it(store):
    make_busy(store, NAME, 100.0, 10.0)
    account(store, now=100.0).seen(200, {})
    assert store.busy(NAME) is None


def test_an_answer_that_was_in_flight_when_the_account_became_busy_does_not_clear_it(store):
    make_busy(store, NAME, 200.0, 90.0)
    account(store, now=100.0).seen(200, {})
    assert store.busy(NAME).until == 200.0


def test_an_answer_that_is_an_error_does_not_clear_the_busy(store):
    make_busy(store, NAME, 100.0, 10.0)
    account(store, now=100.0).seen(500, {})
    assert store.busy(NAME) is not None


def test_busy_until_is_zero_for_an_account_that_is_not_busy_or_whose_busy_is_over(store):
    assert account(store).busy_until() == 0.0
    make_busy(store, NAME, 100.0, 10.0)
    assert account(store, now=100.0).busy_until() == 0.0
    assert account(store, now=99.0).busy_until() == 100.0


def test_the_source_is_the_adapter_of_the_account(store):
    assert account(store).source == "github"
