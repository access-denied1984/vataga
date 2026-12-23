"""The gate and a write the budget refuses (ADR 0016 decision 7): `writing()` and `call_changes()` of the write context, and the settlement of a
write refused by the meter."""
import pytest

from tests.engine.test_write_gate import Writer, wrapped
from vataga.engine.writes import context
from vataga.intake.domain.budget import RateLimited


def meter(method, reads=False):
    """What the transports' meter does for each request: the kind of the request, then what it changes."""
    found = context.writing()
    if not reads and method != "GET":
        context.count_change()
    return found


def test_nothing_is_writing_outside_a_gated_call():
    assert context.writing() is False and context.call_changes() == 0


def test_a_gated_call_is_writing_and_counts_the_requests_that_change_something():
    writer = Writer()
    seen = []
    engine, _ = wrapped(writer)

    def close(*args):
        seen.append((meter("GET", True), meter("PATCH"), meter("POST", True), meter("POST"), context.call_changes()))

    engine.tracker.inner.close = close
    engine.tracker.close(3, "completed")
    assert seen == [(True, True, True, True, 2)]
    assert context.writing() is False and context.call_changes() == 0


def test_the_reads_the_gate_makes_for_a_write_are_writing_too():
    writer = Writer()
    kinds = []
    engine, _ = wrapped(writer)
    original = engine.tracker.inner.closing_reference
    engine.host.inner.pr = lambda number: kinds.append(context.writing()) or original(number) or __import__("vataga.engine.ports", fromlist=["Pr"]).Pr(
        4, "open", "h1", "main", "topic", body="Closes #3")
    engine.host.merge(4, "h1")
    assert kinds and all(kinds)


def test_a_write_refused_before_its_first_change_is_settled_failed_and_raised():
    writer = Writer()
    engine, _ = wrapped(writer)

    def close(*args):
        raise RateLimited("github", 50.0)

    engine.tracker.inner.close = close
    with pytest.raises(RateLimited):
        engine.tracker.close(3, "completed")
    assert writer.settled == [(writer.ops[0][0].id, "failed", None)]


def test_a_write_refused_after_a_read_but_before_any_change_is_settled_failed():
    writer = Writer()
    engine, _ = wrapped(writer)

    def set_status(*args):
        meter("GET", True)
        raise RateLimited("github", 50.0)

    engine.tracker.inner.set_status = set_status
    with pytest.raises(RateLimited):
        engine.tracker.set_status(3, "done")
    assert writer.settled == [(writer.ops[0][0].id, "failed", None)]


def test_a_write_refused_after_a_change_stays_open_and_the_refusal_is_raised():
    writer = Writer()
    engine, _ = wrapped(writer)

    def split(*args):
        meter("POST")
        raise RateLimited("github", 50.0)

    engine.tracker.inner.split = split
    with pytest.raises(RateLimited):
        engine.tracker.split(3, [{"title": "a", "body": "b"}])
    assert writer.settled == []


def test_a_write_the_account_refused_with_its_own_error_is_settled_as_before():
    class Refused(Exception):
        write = "none"
        rate_limited_until = 90.0

    writer = Writer()
    engine, _ = wrapped(writer)
    engine.tracker.inner.close = lambda *args: (_ for _ in ()).throw(Refused("429"))
    with pytest.raises(Refused):
        engine.tracker.close(3, "completed")
    assert writer.settled == [(writer.ops[0][0].id, "failed", None)]


def test_a_rate_refusal_of_the_source_after_a_change_leaves_the_write_open():
    class Refused(Exception):
        write = "none"
        rate_limited_until = 90.0

    writer = Writer()
    engine, _ = wrapped(writer)

    def split(*args):
        meter("POST")
        raise Refused("429")

    engine.tracker.inner.split = split
    with pytest.raises(Refused):
        engine.tracker.split(3, [{"title": "a", "body": "b"}])
    assert writer.settled == []


def test_a_rate_refusal_of_the_read_before_the_write_settles_it_as_untouched():
    writer = Writer()
    engine, calls = wrapped(writer)
    reads = []

    def last_event(number):
        reads.append(number)
        if len(reads) > 1:
            raise RateLimited("github", 50.0)
        return "event-1"

    engine.tracker.inner.last_event = last_event
    with pytest.raises(RateLimited):
        engine.tracker.close(3, "completed")
    assert writer.settled == [(writer.ops[0][0].id, "failed", None)]
    assert len(reads) == 2 and not [c for c in calls if c[0] == "close"]

@pytest.mark.parametrize('prior_change', [False, True])
def test_transport_rate_refusal_settles_only_before_a_successful_change(tmp_path, prior_change):
    from vataga.adapters.github.issues_transport import GitHubError, Transport
    from vataga.intake.adapters.account import Account
    from vataga.intake.adapters.store import FactStore

    store = FactStore(tmp_path / 'facts.db')
    answers = iter([(200, {}, b'{}')] * int(prior_change) + [(429, {'retry-after': '60'}, b'{}')])
    transport = Transport(lambda: 'token', fetch=lambda *args: next(answers))
    transport.meter = Account(store, 'github:account', clock=lambda: 100)
    writer = Writer()
    engine, _ = wrapped(writer)

    def close(*args):
        if prior_change:
            transport.send('PATCH', '/first')
        transport.send('PATCH', '/second')

    engine.tracker.inner.close = close
    try:
        with pytest.raises(GitHubError):
            engine.tracker.close(3, 'completed')
        assert writer.settled == ([] if prior_change else [(writer.ops[0][0].id, 'failed', None)])
    finally:
        store.close()


def test_a_change_with_no_answer_leaves_the_write_open_when_the_next_request_is_refused(tmp_path):
    from vataga.adapters.github.issues_transport import GitHubError, Transport
    from vataga.intake.adapters.account import Account
    from vataga.intake.adapters.store import FactStore
    from vataga.intake.domain.budget import Budget

    def lost(*args):
        raise TimeoutError

    store = FactStore(tmp_path / 'facts.db')
    transport = Transport(lambda: 'token', fetch=lost)
    transport.meter = Account(store, 'github:account', budget=lambda: Budget(1, 60), clock=lambda: 100)
    writer = Writer()
    engine, _ = wrapped(writer)

    def close(*args):
        try:
            transport.send('PUT', '/merge')
        except GitHubError:
            transport.send('GET', '/merge')      # the adapter reads what became of it: the window is full

    engine.tracker.inner.close = close
    try:
        with pytest.raises(RateLimited):
            engine.tracker.close(3, 'completed')
        assert writer.settled == []
    finally:
        store.close()
