"""The core's passes of a repository one of whose sources is busy (ADR 0016 decisions 3 and 7), through `run_passes` of a `Core` that is never
started: its pool runs a pass in the caller's thread."""
from concurrent.futures import Future
from dataclasses import dataclass
from types import SimpleNamespace

import pytest

from vataga import shipped
from vataga.dispatch.adapters import serve
from vataga.dispatch.adapters.store import Store
from vataga.engine import settings
from vataga.intake.domain.cache import Key
from vataga.intake.start import open_intake

INTERVAL, BUSY = 900, 60


class Inline:
    """A pool whose work is done when `submit` returns."""

    def submit(self, call, *args):
        done = Future()
        done.set_result(call(*args))
        return done

    def shutdown(self, wait):
        pass


class Source:
    """A tracker or a code host with empty lists; `calls` takes the name of each list read."""

    def __init__(self, calls):
        self.calls = calls

    def queue(self):
        self.calls.append("queue")
        return []

    def open_prs(self):
        self.calls.append("open_prs")
        return []

    def lists(self):
        return []


@dataclass
class Engine:
    loaded: object
    repository: str
    tracker: Source
    host: Source
    git: object = None
    intake: object = None


class Found(list):
    tasks = {}


def core_of(tmp_path, extra=""):
    """A core of a pulled alpha, its clock the test's (`core.now`), its store and cache open, and no thread of its own."""
    machine = tmp_path / "machine.toml"
    machine.write_text("")
    (tmp_path / "engine.toml").write_text(
        '[repositories.alpha]\nengine = "new"\ncore = "pull"\ntracker = "fake:alpha"\ncode_host = "github"\nbase = "main"\n'
        + extra + f"[sources.default]\npoll_interval = {INTERVAL}\n")
    now = [1000.0]
    core = serve.Core(machine, state=tmp_path / "state", pool=Inline(), clock=lambda: now[0], log=lambda text: None,
                      checkout=SimpleNamespace(head=lambda: None))
    core.now, core.calls = now, []
    core.store = Store(tmp_path / "core.db", ttl=60, keep=10)
    core.intake = open_intake(tmp_path / "core.db", core.clock, core.log)
    loaded = settings.load("alpha", machine, shipped=shipped.DIR)
    core.cache["alpha"] = Engine(loaded, "alpha", Source(core.calls), Source(core.calls), intake=core.intake)
    return core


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
