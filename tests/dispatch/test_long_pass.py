"""A discovery pass that lasts holds no task: what a step waits for is read, and the task made ready, while the pass runs.
Through a `Core` that is never started; a pass is held in flight, or a turn is taken from inside it."""
from concurrent.futures import Future

import pytest

from tests.dispatch.unstarted_core import INTERVAL, Found, Inline, core_of
from vataga.dispatch.adapters import serve
from vataga.dispatch.domain.lease import Executor, Ready
from vataga.engine import run
from vataga.engine.decisions import Wait
from vataga.intake.domain.cache import Key

WAITED = Key("host", "pr_for_branch", ("sp-1",), "alpha")


class LongPass(Inline):
    """A pool whose pass does not end: every other work is done when `submit` returns."""

    def submit(self, call, *args):
        return Future() if call.__name__ == "discover" else super().submit(call, *args)


class Threaded(Inline):
    """As a real pool, the future keeps what the work raised."""

    def submit(self, call, *args):
        try:
            return super().submit(call, *args)
        except Exception as error:
            failed = Future()
            failed.set_exception(error)
            return failed


@pytest.fixture
def core(tmp_path, monkeypatch):
    found = core_of(tmp_path)
    found.lists_task = lambda engine, ref: True      # its tracker's queue is empty, and `read_queue` is stubbed
    host = found.cache["alpha"].host
    host.pr_for_branch = lambda branch: found.calls.append("pr_for_branch")
    found.readied = []
    monkeypatch.setattr(serve.events, "record_event",
                        lambda store, kind, repository, reference, data, now: found.readied.append((kind, reference)))
    monkeypatch.setattr(serve, "read_queue", lambda through, now: None)
    yield found
    found.shutdown()


def waits(core):
    """alpha#1 waits for a fact the cache holds as stale; the source answers what the cache held."""
    core.intake.store.put(WAITED, "github", None, None, core.clock())
    core.intake.store.mark_stale([WAITED])
    core.intake.store.add_wanted(WAITED, "alpha#1", core.clock())


def turns(core):
    """The read starts in the first and is harvested in the second."""
    core.read_what_is_waited_for(core.clock())
    core.read_what_is_waited_for(core.clock())


def discovery(monkeypatch, body):
    """The pass's discovery is `body(through)`."""
    def find(through, **kwargs):
        body(through)
        return Found()
    monkeypatch.setattr(serve.daemon, "find", find)


def test_a_fact_a_step_waits_for_is_read_while_a_pass_runs(core):
    core.pool = LongPass()
    core.run_passes(core.clock())
    waits(core)
    turns(core)
    assert not core.passing["alpha"].done()
    assert core.calls == ["pr_for_branch"] and core.readied == [("read", "alpha#1")]


def test_a_task_whose_fact_the_pass_itself_read_is_ready_before_the_pass_ends(core, monkeypatch):
    during = []

    def body(through):
        waits(core)
        through.host.pr_for_branch("sp-1")
        turns(core)
        during.extend(core.readied)

    discovery(monkeypatch, body)
    core.run_passes(core.clock())
    core.run_passes(core.clock())
    turns(core)
    assert during == [("read", "alpha#1")]
    assert core.readied == [("read", "alpha#1")], "the end of the pass does not ready it again"


def test_a_pass_that_fails_loses_no_task_whose_fact_it_read(core, monkeypatch):
    def body(through):
        waits(core)
        through.host.pr_for_branch("sp-1")
        raise OSError("no answer")

    discovery(monkeypatch, body)
    core.pool = Threaded()
    core.run_passes(core.clock())
    core.run_passes(core.clock())
    turns(core)
    assert core.readied == [("read", "alpha#1")]


class HeldPass(Inline):
    """A pool whose passes end when the test ends them (`passes[n].set_result`)."""

    def __init__(self):
        self.passes = []

    def submit(self, call, *args):
        if call.__name__ != "discover":
            return super().submit(call, *args)
        self.passes.append(Future())
        return self.passes[-1]


def turn(core, seconds):
    core.now[0] += seconds
    core.harvest(core.clock())
    core.run_passes(core.clock())
    core.dispatch(core.clock())


def waiting_during_a_pass(core):
    """alpha#1 is ready while a pass is held in flight; each of its steps waits for what only the next read may end. Returns the steps."""
    core.cache["alpha"].state = core.state
    stepped = []

    def step(engine, ref):
        stepped.append(core.clock())
        return run.Outcome(Wait("merge"), None, "checks pending")

    core.pool, core.step, core.executor = HeldPass(), step, Executor(core.machine, 1)
    core.may_start = lambda repository: True        # its mode is not the rule here
    core.run_passes(core.clock())
    core.store.add_ready(Ready("alpha#1", "alpha", "changed", core.clock(), core.clock()))
    return stepped


def test_a_task_due_at_the_next_pass_is_stepped_once_while_a_pass_runs(core):
    stepped = waiting_during_a_pass(core)
    for seconds in (0, 1, INTERVAL, 1, 1, 3 * INTERVAL, 1):
        turn(core, seconds)
    assert len(stepped) == 1
    core.pool.passes[0].set_result((None, None, []))
    for seconds in (1, 1, 1):
        turn(core, seconds)
    assert len(core.pool.passes) == 2 and len(stepped) == 2, "it is due when the next pass begins, once"


def test_a_task_held_for_the_next_pass_is_due_when_a_restarted_core_begins_one(core, tmp_path):
    waiting_during_a_pass(core)
    for seconds in (0, 1):
        turn(core, seconds)
    assert not core.store.ready(core.clock()), "held while the pass runs"
    restarted = core_of(tmp_path)
    restarted.pool, restarted.now[0] = HeldPass(), core.clock()
    try:
        restarted.run_passes(restarted.clock())
        assert [item.reference for item in restarted.store.ready(restarted.clock())] == ["alpha#1"]
    finally:
        restarted.shutdown()


def test_a_key_one_read_is_at_is_not_read_by_another(core):
    """A pass and the read of what is waited for go side by side: a failing read done twice would be counted twice against the task."""
    def refused(branch):
        core.calls.append("pr_for_branch")
        if len(core.calls) == 1:
            core.intake.read_waited(core.engine("alpha"))       # the other reader, while this one is at the key
        raise OSError("no answer")

    core.cache["alpha"].host.pr_for_branch = refused
    waits(core)
    core.intake.read_waited(core.engine("alpha"))
    assert core.calls == ["pr_for_branch"]


def test_the_git_remote_is_fetched_under_the_lock_of_its_repository(core):
    """Two `git fetch` of one repository may fail on each other's ref locks."""
    locked = []

    class Git:
        def fetch(self, *specs):
            locked.append(core.intake.fetching["alpha"].locked())

    core.cache["alpha"].git = Git()
    core.intake.git_pass(core.engine("alpha"))
    assert locked and all(locked)
