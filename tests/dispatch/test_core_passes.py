"""The core's passes of a repository one of whose sources is busy (ADR 0016 decisions 3 and 7), through `run_passes` of a `Core` that is never
started: its pool runs a pass in the caller's thread."""
from types import SimpleNamespace

import pytest

from tests.dispatch.unstarted_core import INTERVAL, Found, core_of
from vataga.dispatch.adapters import serve
from vataga.intake.domain.cache import Key

BUSY = 60


def built(tmp_path, monkeypatch, extra=""):
    """The discovery of these tests starts from the tracker queue alone; which tasks it would find is not their rule."""
    def find(through, **kwargs):
        through.tracker.queue()
        return Found()
    monkeypatch.setattr(serve.daemon, "find", find)
    monkeypatch.setattr(serve, "read_queue", lambda through, now: None)
    core = core_of(tmp_path, extra)
    core.cache["alpha"].host.lists = lambda: [("open_prs", ())]
    return core


@pytest.fixture
def core(tmp_path, monkeypatch):
    found = built(tmp_path, monkeypatch)
    yield found
    found.shutdown()


@pytest.fixture
def queue_only(tmp_path, monkeypatch):
    """As `core`, its workflows starting from the tracker queue alone: the discovery does not need the code host, though a pass lists it."""
    found = built(tmp_path, monkeypatch, 'enabled_workflows = ["task"]\n')
    yield found
    found.shutdown()


def passes(core):
    """A turn of the passes: the one that is due starts, ends and is harvested."""
    core.run_passes(core.clock())
    core.run_passes(core.clock())


def advance(core, seconds):
    core.now[0] += seconds


def refuse(core, kind):
    core.intake.account(core.engine("alpha"), kind).refused(core.clock() + BUSY)


def reads(core, name):
    return core.calls.count(name)

def test_the_pass_after_one_a_busy_source_ended_comes_when_the_source_may_be_asked(core):
    refuse(core, "tracker")
    until = core.clock() + BUSY
    passes(core)
    assert core.next_pass["alpha"] == until


def test_a_marked_list_brings_no_pass_before_a_busy_source_may_be_asked(core):
    passes(core)
    advance(core, INTERVAL + 1)       # the cached lists are old: the discovery needs the source again
    refuse(core, "tracker")
    passes(core)       # the due pass: the busy tracker ends it
    read = reads(core, "open_prs")
    core.intake.store.mark_stale([Key("host", "open_prs", ())])       # a list of the free source: only the wait for the busy one holds the pass
    for _ in range(3):
        advance(core, 1)
        passes(core)
    assert reads(core, "open_prs") == read and not core.passing
    advance(core, BUSY)
    passes(core)
    assert reads(core, "open_prs") == read + 1


def test_a_busy_source_the_discovery_does_not_need_holds_no_pass(queue_only):
    refuse(queue_only, "host")
    due = queue_only.clock() + INTERVAL
    passes(queue_only)
    assert queue_only.next_pass["alpha"] == due


def test_a_marked_list_of_the_other_source_brings_the_pass_while_one_is_busy(queue_only):
    passes(queue_only)
    refuse(queue_only, "host")
    queue_only.intake.store.mark_stale([Key("tracker", "queue", ())])
    read = reads(queue_only, "queue")
    advance(queue_only, 1)
    passes(queue_only)
    assert reads(queue_only, "queue") > read


def test_a_marked_list_of_the_busy_source_brings_no_pass(queue_only):
    passes(queue_only)
    refuse(queue_only, "host")
    queue_only.intake.store.mark_stale([Key("host", "open_prs", ())])
    read = reads(queue_only, "queue")
    for _ in range(3):
        advance(queue_only, 1)
        passes(queue_only)
    assert reads(queue_only, "queue") == read
