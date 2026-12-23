"""`Budget`, `account_of` and `until_of` (ADR 0016 decisions 3 and 7)."""
import pytest

from vataga.intake.domain.budget import Budget, RateLimited, account_of, source_of, until_of


def test_a_window_with_room_lets_a_request_go():
    assert Budget(10, 60).room([1.0] * 9, "read", 30.0) == 0.0


def test_a_full_window_names_when_its_oldest_request_leaves():
    assert Budget(3, 60).room([10.0, 20.0, 30.0], "write", 40.0) == 70.0


def test_a_request_leaves_the_window_exactly_one_window_after_it():
    assert Budget(1, 60).room([10.0], "write", 69.9) == 70.0
    assert Budget(1, 60).room([10.0], "write", 70.0) == 0.0


def test_a_read_needs_more_room_than_the_reserve_a_write_one_request():
    budget = Budget(40, 60, writes_reserve=20)
    spent = [5.0] * 20
    assert budget.room(spent, "write", 10.0) == 0.0
    assert budget.room(spent, "read", 10.0) == 65.0
    assert budget.room(spent[:19], "read", 10.0) == 0.0


def test_a_read_waits_for_as_many_requests_to_leave_as_it_is_short_of_room():
    budget = Budget(4, 60, writes_reserve=2)         # a read needs 3 free
    assert budget.room([1.0, 2.0, 3.0], "read", 10.0) == 62.0      # 1 free, 2 short: the second oldest must leave


def test_a_reserve_as_large_as_the_budget_still_lets_a_read_go_in_an_empty_window():
    assert Budget(5, 60, writes_reserve=9).room([], "read", 1.0) == 0.0
    assert Budget(5, 60, writes_reserve=9).room([1.0], "read", 2.0) == 61.0


def test_an_unknown_kind_is_refused():
    with pytest.raises(ValueError):
        Budget(1, 1).room([], "peek", 0.0)


def test_an_account_names_its_adapter_host_and_credentials_and_no_secret():
    assert account_of("github", "api.github.com", "/home/me/token") == "github:api.github.com:/home/me/token"
    assert account_of("tracko", "", "rzd") == "tracko:rzd"
    assert source_of("github:api.github.com:gh") == "github" and source_of("tracko:rzd") == "tracko"


def test_retry_after_in_seconds_is_the_time_a_refusal_names():
    assert until_of(429, {"retry-after": "120"}, 1000.0) == 1120.0


def test_retry_after_as_a_date_is_the_time_it_names():
    assert until_of(429, {"retry-after": "Thu, 01 Jan 1970 00:20:00 GMT"}, 100.0) == 1200.0


def test_the_reset_is_the_time_when_there_is_no_retry_after():
    assert until_of(403, {"x-ratelimit-reset": "5000"}, 1000.0) == 5000.0


def test_a_reset_in_the_past_or_none_at_all_is_a_minute_from_now():
    assert until_of(429, {"x-ratelimit-reset": "10"}, 1000.0) == 1060.0
    assert until_of(429, {}, 1000.0) == 1060.0
    assert until_of(429, {"retry-after": "soon"}, 1000.0) == 1060.0


def test_rate_limited_passes_every_except_exception():
    try:
        try:
            raise RateLimited("github", 5.0)
        except Exception:       # noqa: BLE001 - what the engine's handlers do
            pytest.fail("an except Exception swallowed it")
    except RateLimited as raised:
        assert (raised.source, raised.until) == ("github", 5.0)
