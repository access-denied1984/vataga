"""`Cached`: a step's reads come from the cache until its first write and from the source after it (ADR 0016 decision 6)."""
import pytest

from vataga.engine.ports import Pr, Task
from vataga.engine.writes import context
from vataga.intake.adapters.cached import Cached
from vataga.intake.adapters.store import FactStore
from vataga.intake.application.passes import apply_read
from vataga.intake.domain.cache import Key, NeedsFacts

TASK = Key("tracker", "task", (1,))
PR = Key("host", "pr_for_branch", ("feat/1",))
HEAD = Key("host", "branch_head", ("develop",))


class Source:
    """A tracker and a host in one: every call is noted."""

    def __init__(self):
        self.calls = []

    def task(self, number):
        self.calls.append(("task", number))
        return Task(number, "t", "open", "queue", "u", "b")

    def pr_for_branch(self, branch):
        self.calls.append(("pr_for_branch", branch))
        return Pr(5, "open", "A", "develop", branch)

    def branch_head(self, branch):
        self.calls.append(("branch_head", branch))
        return "T"

    def set_status(self, number, event):
        self.calls.append(("set_status", number, event))
        return True

    def checks(self, head):
        self.calls.append(("checks", head))
        return "passed"

    def closing_reference(self, number):
        return f"Closes #{number}"


@pytest.fixture
def store(tmp_path):
    found = FactStore(tmp_path / "core.db")
    yield found
    found.close()


def cached(store, port, kind, sent=lambda: False, now=lambda: 100.0):
    return Cached(port, "github", "github:x", wrote=sent, kind=kind, store=store, now=now, max_age=900, poll_interval=60)


def test_a_fresh_entry_is_answered_with_no_request(store):
    apply_read(store, "github", TASK, Task(1, "cached", "open", "queue", "u", "b"), None, 90.0, {})
    source = Source()
    with context.using("app#1", (0, "", 0), "step"):
        assert cached(store, source, "tracker").task(1).title == "cached"
    assert source.calls == []
    assert store.readers(TASK) == ["app#1"]


def test_a_missing_entry_waits_for_the_source_and_is_wanted(store):
    source = Source()
    with context.using("app#1", (0, "", 0), "step"):
        with pytest.raises(NeedsFacts) as raised:
            cached(store, source, "tracker").task(1)
    assert (raised.value.source, raised.value.keys) == ("github", [TASK])
    assert source.calls == [] and store.wanted() == [(TASK, "app#1")]


def test_a_stale_entry_waits_too(store):
    apply_read(store, "github", TASK, "old", None, 99.0, {})
    store.mark_stale([TASK])
    with context.using("app#1", (0, "", 0), "step"), pytest.raises(NeedsFacts):
        cached(store, Source(), "tracker").task(1)


def test_a_pending_value_is_stale_after_the_poll_interval(store):
    apply_read(store, "github", Key("host", "checks", ("abc",)), "pending", None, 10.0, {})
    with context.using("app#1", (0, "", 0), "step"), pytest.raises(NeedsFacts):
        cached(store, Source(), "host", now=lambda: 80.0).checks("abc")


def test_after_the_first_write_every_read_goes_to_the_source_and_refreshes_the_cache(store):
    source, wrote = Source(), []
    with context.using("app#1", (0, "", 0), "step"):
        port = cached(store, source, "tracker", sent=lambda: bool(wrote))
        wrote.append(1)
        assert port.task(1).title == "t"
    assert source.calls == [("task", 1)]
    assert store.entry(TASK).value.title == "t" and not store.entry(TASK).stale


def test_a_write_goes_to_the_source_and_makes_what_it_touched_stale(store):
    apply_read(store, "github", TASK, "old", None, 90.0, {})
    source = Source()
    with context.using("app#1", (0, "", 0), "step"):
        assert cached(store, source, "tracker").set_status(1, "review") is True
    assert source.calls == [("set_status", 1, "review")]
    assert store.entry(TASK).stale


def test_what_is_no_read_goes_through(store):
    assert cached(store, Source(), "tracker").closing_reference(3) == "Closes #3"


def test_a_write_that_raises_still_makes_what_it_touched_stale(store):
    apply_read(store, "github", TASK, "old", None, 90.0, {})

    class Failing(Source):
        def set_status(self, number, event):
            raise TimeoutError("the server may have acted")

    with context.using("app#1", (0, "", 0), "step"):
        with pytest.raises(TimeoutError):
            cached(store, Failing(), "tracker").set_status(1, "review")
    assert store.entry(TASK).stale


def test_a_dedupe_check_by_marker_always_goes_to_the_source(store):
    """`find_marked` guards the creation of a card: a cached `[]` would let a re-run create a duplicate."""

    class Marked:
        def __init__(self):
            self.answers = [[], [7]]

        def find_marked(self, marker):
            return self.answers.pop(0)

    source = Marked()
    with context.using("app#1", (0, "", 0), "step"):
        port = cached(store, source, "tracker")
        assert port.find_marked("m") == []
        assert port.find_marked("m") == [7]


def test_a_merge_makes_stale_the_issues_it_closes_as_the_gate_scoped_it(store, tmp_path):
    """The scopes are the gate's (`scopes._merge`): the issues the PR closes, not a table of the cache's own."""
    from types import SimpleNamespace

    from vataga.engine.writes import gate

    class Host(Source):
        def pr(self, number):
            return Pr(number, "open", "A", "develop", "feat/1", body="Closes #9")

        def merge(self, number, head):
            self.calls.append(("merge", number, head))

    engine = SimpleNamespace(repository="o/a", tracker=Source(), host=Host(), git=Source())
    gate.protect(engine, gate.LocalWriter(tmp_path))
    for key in (Key("tracker", "task", (9,)), Key("tracker", "blocking", (9,)), TASK):
        apply_read(store, "github", key, "old", None, 90.0, {})
    with context.using("app#2", (0, "", 0), "merge"):
        cached(store, engine.host, "host").merge(4, "A")
    assert store.entry(Key("tracker", "task", (9,))).stale
    assert store.entry(Key("tracker", "blocking", (9,))).stale
    assert not store.entry(TASK).stale
