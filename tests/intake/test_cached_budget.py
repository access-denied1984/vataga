"""`Cached` and a refusal for the rate: the account becomes busy and nobody sleeps; a busy or full account sends nothing (ADR 0016 decision 7)."""
import pytest

from vataga.engine.ports import Task
from vataga.engine.writes import context
from vataga.intake.adapters.account import Account
from vataga.intake.adapters.cached import Cached
from vataga.intake.adapters.store import FactStore
from vataga.intake.application.budget import make_busy
from vataga.intake.application.passes import apply_read
from vataga.intake.domain.budget import Budget, RateLimited
from vataga.intake.domain.cache import Key, NeedsFacts

ACCOUNT = "tracko:rzd"
TASK = Key("tracker", "task", (1,))


class Refused(Exception):
    """What a transport raises for a 429: its own error with the time the source takes requests again."""

    def __init__(self, until):
        super().__init__("429")
        self.rate_limited_until = until


class Tracko:
    def __init__(self, refuse=None):
        self.calls, self.refuse = [], refuse

    def task(self, number):
        self.calls.append(("task", number))
        if self.refuse:
            raise self.refuse
        return Task(number, "t", "open", "queue", "u", "b")

    def set_status(self, number, event):
        self.calls.append(("set_status", number, event))
        if self.refuse:
            raise self.refuse
        return True

    def find_marked(self, marker):
        self.calls.append(("find_marked", marker))
        if self.refuse:
            raise self.refuse
        return []

    def closing_reference(self, number):
        return f"Closes #{number}"


@pytest.fixture
def store(tmp_path):
    found = FactStore(tmp_path / "core.db")
    yield found
    found.close()


def cached(store, port, *, now=100.0, sent=lambda: False, account=ACCOUNT, budget=None, metered=True):
    limits = Account(store, account, budget=lambda: budget, clock=lambda: now, metered=metered)
    return Cached(port, "tracko", limits, wrote=sent, kind="tracker", store=store, now=lambda: now, max_age=900, poll_interval=60)


def test_a_refusal_makes_the_account_busy_until_the_time_it_names_and_raises_rate_limited(store):
    source = Tracko(Refused(220.0))
    with context.using("rzd#1", (0, "", 0), "step"), pytest.raises(RateLimited) as raised:
        cached(store, source, sent=lambda: True).task(1)
    assert (raised.value.source, raised.value.until) == ("tracko", 220.0)
    assert store.busy(ACCOUNT).until == 220.0 and store.busy(ACCOUNT).since == 100.0


def test_a_busy_account_sends_nothing_and_a_miss_does_not_wait_for_facts(store):
    make_busy(store, ACCOUNT, 220.0, 100.0)
    source = Tracko()
    with context.using("rzd#1", (0, "", 0), "step"), pytest.raises(RateLimited) as raised:
        cached(store, source).task(1)
    assert raised.value.until == 220.0 and source.calls == []
    assert store.wanted() == [(TASK, "rzd#1")]           # the pass reads it once the source takes requests again


def test_a_fresh_entry_is_answered_while_the_account_is_busy_for_it_needs_no_request(store):
    apply_read(store, "tracko", TASK, Task(1, "cached", "open", "queue", "u", "b"), None, 90.0, {})
    make_busy(store, ACCOUNT, 220.0, 100.0)
    with context.using("rzd#1", (0, "", 0), "step"):
        assert cached(store, Tracko()).task(1).title == "cached"


def test_a_write_to_a_busy_account_is_not_sent(store):
    make_busy(store, ACCOUNT, 220.0, 100.0)
    source = Tracko()
    with context.using("rzd#1", (0, "", 0), "step"), pytest.raises(RateLimited):
        cached(store, source).set_status(1, "review")
    assert source.calls == []


def test_a_call_that_is_no_read_but_reaches_the_source_is_refused_when_busy_too(store):
    make_busy(store, ACCOUNT, 220.0, 100.0)
    source = Tracko()
    with pytest.raises(RateLimited):
        cached(store, source).find_marked("m")
    assert source.calls == []


def test_a_call_that_needs_no_request_goes_through_while_busy(store):
    make_busy(store, ACCOUNT, 220.0, 100.0)
    assert cached(store, Tracko()).closing_reference(3) == "Closes #3"


def test_a_busy_account_that_took_its_time_is_asked_again(store):
    make_busy(store, ACCOUNT, 220.0, 100.0)
    source = Tracko()
    with context.using("rzd#1", (0, "", 0), "step"):
        assert cached(store, source, now=220.0, sent=lambda: True).task(1).title == "t"
    assert source.calls == [("task", 1)]


def test_a_write_the_source_refused_makes_what_it_touched_stale_and_the_account_busy(store):
    apply_read(store, "tracko", TASK, "old", None, 90.0, {})
    with context.using("rzd#1", (0, "", 0), "step"), pytest.raises(RateLimited):
        cached(store, Tracko(Refused(300.0))).set_status(1, "review")
    assert store.busy(ACCOUNT).until == 300.0 and store.entry(TASK).stale


def test_a_miss_of_a_full_account_raises_the_time_room_comes_and_stays_wanted(store):
    for at in (50.0, 60.0):
        store.add_spent(ACCOUNT, at, 0.0)
    source = Tracko()
    with context.using("rzd#1", (0, "", 0), "step"), pytest.raises(RateLimited) as raised:
        cached(store, source, budget=Budget(2, 60)).task(1)
    assert raised.value.until == 110.0 and source.calls == [] and store.wanted() == [(TASK, "rzd#1")]


def test_a_miss_of_an_account_with_room_waits_for_facts_as_before(store):
    with context.using("rzd#1", (0, "", 0), "step"), pytest.raises(NeedsFacts):
        cached(store, Tracko(), budget=Budget(2, 60)).task(1)


def test_a_plugin_that_counts_no_requests_of_its_own_is_spent_once_per_port_call(store):
    source = Tracko()
    port = cached(store, source, budget=Budget(2, 60), sent=lambda: True, metered=False)
    with context.using("rzd#1", (0, "", 0), "step"):
        port.task(1)
        port.task(1)
        with pytest.raises(RateLimited) as raised:
            port.task(1)
    assert raised.value.until == 160.0 and len(source.calls) == 2 and store.spent(ACCOUNT, 0.0) == [100.0, 100.0]


def test_a_port_with_a_meter_of_its_own_is_not_spent_again_per_call(store):
    source = Tracko()
    port = cached(store, source, budget=Budget(1, 60), sent=lambda: True, metered=True)
    with context.using("rzd#1", (0, "", 0), "step"):
        port.task(1)
        port.task(1)
    assert store.spent(ACCOUNT, 0.0) == []        # the transport's meter spends (`Account.__call__`), not the call


def test_an_account_with_no_budget_and_no_refusal_is_no_limit(store):
    source = Tracko()
    with context.using("rzd#1", (0, "", 0), "step"):
        for _ in range(5):
            cached(store, source, sent=lambda: True, metered=False).task(1)
    assert len(source.calls) == 5
