"""The core's own rules over the fake world of `tests/product/update_world.py`: a step that raises, a slot, the order."""
import time
from concurrent.futures import Future
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from tests.dispatch.test_long_pass import Threaded
from tests.dispatch.unstarted_core import INTERVAL, core_of
from tests.engine.older_scheme import pin_older
from tests.product import core_driver
from tests.product.update_world import UpdateWorld
from vataga.dispatch.adapters.listened import Listened
from vataga.dispatch.adapters.store import NO_GENERATION
from vataga.dispatch.application import problems as cases
from vataga.dispatch.application.ready import Read, found, left_before_start, record_event, yields_to_a_read
from vataga.dispatch.domain import problems as rules
from vataga.dispatch.domain.lease import Executor, Lease
from vataga.dispatch.domain.ready import leaves_queue, reads_queue_before_start
from vataga.engine import inbox, problems, refs
from vataga.engine.adapters import github
from vataga.engine.decisions import Step, Wait
from vataga.engine.journal import Journal
from vataga.engine.ports import QueueEntry, Task
from vataga.engine.run import Outcome
from vataga.intake.domain.budget import RateLimited


class Broken(Exception):
    failed_step = ("worker", "")


def raises(engine, ref):
    raise Broken("boom")


@pytest.fixture
def world(tmp_path):
    made = []

    def make(**kw):
        made.append(UpdateWorld(tmp_path, repositories=("alpha",), pulled=("alpha",), **kw))
        return made[0]
    yield make
    for found in made:
        found.stop()


def quiet(world):
    """Every step and every discovery pass in flight has ended: a turn whose pass is still running finds nothing to step."""
    for core in world.cores:
        for future in list(core.passing.values()):
            future.exception(timeout=10)
        for flight in list(core.flights.values()):
            flight.future.exception(timeout=10)


def settle_turns(world, count=4):
    for _ in range(count):
        world.advance(world.poll_interval + 1)
        world.tick()
        quiet(world)
    world.tick()


def test_a_step_that_raises_is_journalled_and_tried_again_at_the_next_pass(world):
    found = world(fake=raises)
    settle_turns(found, 2)
    errors = [e for e in Journal("alpha", 1, found.state).read() if e.get("error") == "worker"]
    assert errors and errors[0]["source"] == "core"
    assert found.core.store.lease("alpha#1") is None
    assert [row.reference for row in found.core.store.ready(found.clock() + found.poll_interval + 1)] == ["alpha#1"], "ready at the next pass"


def older_round(found):
    pin_older(Journal("alpha", 1, found.state), found.core.engine("alpha").loaded, "alpha")


def test_a_step_that_raises_failures_times_asks_the_owner_and_is_stepped_no_more(world):
    found = world(fake=raises)
    older_round(found)
    limit = found.core.value("daemon.failures")
    settle_turns(found, limit + 4)
    entries = Journal("alpha", 1, found.state).read()
    assert sum(1 for e in entries if e.get("error") == "worker") == limit
    assert [e for e in entries if "asked" in e][-1]["asked"].endswith("gave up")
    steps = len(found.core_steps("alpha"))
    settle_turns(found, 3)
    assert len(found.core_steps("alpha")) == steps, "nothing is stepped while the question is open"


def ends(entry, outcome):
    """A step that journals `entry` and ends with `outcome`, as a step that was refused, lost or `failed` does."""
    def step(engine, ref):
        Journal(engine.repository, ref.name(), engine.state).append({**entry, "source": "engine"})
        return outcome
    return step


@pytest.mark.parametrize("node, entry, result", [
    ("worker", {"aborted": "worker", "reason": "refused"}, None),
    ("setup", {"step": "setup", "result": "failed"}, "failed"),        # `setup` is tagged `retries`
], ids=["refused", "failed result of a retries node"])
def test_a_step_that_fails_without_raising_asks_at_the_failures_bound_and_is_stepped_no_more(world, node, entry, result):
    found = world(fake=ends(entry, Outcome(Step(node), result)))
    older_round(found)
    limit = found.core.value("daemon.failures")
    settle_turns(found, limit + 4)
    entries = Journal("alpha", 1, found.state).read()
    assert len(found.core_steps("alpha")) == limit
    assert [e["asked"] for e in entries if "asked" in e] == [f"{node}: gave up"]


def test_a_lost_run_is_run_again_at_once_until_the_lost_bound_asks_the_owner(world):
    found = world(fake=ends({"aborted": "worker", "lost": True}, Outcome(Step("worker"))))
    older_round(found)
    limit = found.core.value("daemon.lost_limit")
    settle_turns(found, 1)
    for _ in range(limit + 4):        # the clock stands still: only a task that is ready at once is stepped
        found.tick()
        quiet(found)
    entries = Journal("alpha", 1, found.state).read()
    assert len(found.core_steps("alpha")) == limit
    assert [e["asked"] for e in entries if "asked" in e] == ["worker: gave up"]


def test_the_core_asks_nothing_while_an_answer_holds_the_task(world, monkeypatch):
    found = world(fake=raises)
    older_round(found)
    value = found.core.value
    monkeypatch.setattr(found.core, "value", lambda key: 0 if key == "inbox.answer_wait" else value(key))      # the setting's least is 1 s
    journal = Journal("alpha", 1, found.state)
    for _ in range(found.core.value("daemon.failures")):
        journal.append({"error": "worker", "reason": "boom", "source": "core"})
    flight = SimpleNamespace(lease=SimpleNamespace(reference="alpha#1"), ref=refs.of_name(found.core.loaded, "alpha", "1"), engine=found.core.engine("alpha"))
    with inbox.step_lock(journal, 0):
        assert not found.core.give_up(flight, journal, "worker", "boom")
    assert not [e for e in journal.read() if "asked" in e]
    assert found.core.give_up(flight, journal, "worker", "boom")


def test_a_ready_task_waits_while_the_slots_are_full_and_goes_in_the_order_of_its_class(world):
    found = world(fake=lambda engine, ref: Outcome(Wait("idle"), None, "", retry=False), queue={"parallel": 1})
    found.world.labels[1] = "backlog"
    found.block("alpha", 2)
    record_event(found.core.store, "hook", "alpha", "alpha#2", {}, found.clock())
    found.tick()
    record_event(found.core.store, "hook", "alpha", "alpha#3", {}, found.clock())
    found.tick()
    assert list(found.core.flights) == ["alpha#2"] and [row.reference for row in found.core.store.ready(found.clock())] == ["alpha#3"]
    found.release("alpha", 2)
    settle_turns(found, 2)
    assert found.core_steps("alpha") == ["alpha#2", "alpha#3"]


def test_a_task_not_begun_that_waits_for_its_facts_is_not_overtaken():
    """One slot is free and alpha#3, first in the owner's order, waits for its facts: alpha#2 does not take it, a task above alpha#3 would."""
    first = Read("alpha#3", 3, (1,), since=0.0, startable=True)
    assert yields_to_a_read(3, (2,), 1, {"alpha": 1}, [first], taken=[], now=1.0, hold=60)
    assert not yields_to_a_read(3, (0,), 1, {"alpha": 1}, [first], taken=[], now=1.0, hold=60)


def test_a_task_that_a_hook_names_is_stepped_even_when_no_pass_found_it(world):
    found = world(fake=lambda engine, ref: Outcome(Step("next"), "ok", more=False))
    found.world.labels[1] = "backlog"
    record_event(found.core.store, "hook", "alpha", "alpha#5", {}, found.clock())
    found.tick()
    quiet(found)
    assert "alpha#5" in found.core_steps("alpha")


def test_with_every_thread_hung_the_core_starts_no_step_and_the_notice_says_so(world):
    found = world(fake=lambda engine, ref: Outcome(Wait("idle"), None, "", retry=False), queue={"parallel": 1}, engine_extra="[core]\nspare_threads = 1\n")
    found.world.labels[1] = "backlog"
    for number in (2, 3, 4):
        found.block("alpha", number)
        record_event(found.core.store, "hook", "alpha", f"alpha#{number}", {}, found.clock())
    found.tick()
    found.advance(found.core.value("core.step_timeout"))
    found.tick()                                    # alpha#2 is hung: its slot is freed, alpha#3 starts
    found.advance(found.core.value("core.step_timeout"))
    found.tick()                                    # alpha#3 is hung too: both threads of the pool are
    shown = lambda: [item.step for item in inbox.listing(found.state, found.engines.get, lambda reference: None) if item.id == "0"]
    assert len(shown()) == 3 and any("every thread of the core's pool is hung" in text for text in shown())
    assert sorted(found.core.flights) == ["alpha#2", "alpha#3"], "alpha#4 waits: no thread is free"
    found.release("alpha", 2)
    found.core.flights["alpha#2"].future.result(timeout=10)
    found.tick()
    assert not any("every thread" in text for text in shown()) and not any("alpha#2" in text for text in shown())


def test_a_new_epoch_does_not_report_the_hung_steps_of_an_earlier_one(world):
    found = world(fake=lambda engine, ref: Outcome(Wait("idle"), None, "", retry=False))
    found.core.store.connection().execute("INSERT INTO hung VALUES (?, ?, ?)", ("alpha#9", "worker", found.clock()))
    found.kill_core()
    core = found.start_core()
    assert core.store.hung() == {}


def test_the_runs_of_a_step_in_flight_are_marked_as_it_goes(world):
    found = world(fake=lambda engine, ref: Outcome(Wait("idle"), None, "", retry=False))
    found.world.labels[1] = "backlog"
    marked = []
    found.core.mark = lambda reference, engine, ref: marked.append(reference)
    found.block("alpha", 2)
    record_event(found.core.store, "hook", "alpha", "alpha#2", {}, found.clock())
    found.tick()
    marked.clear()
    found.advance(found.core.value("core.watch_interval"))
    found.tick()
    assert "alpha#2" in marked, "a run the step began after it was marked is marked at the next look"
    found.release("alpha", 2)


def test_a_poll_that_blocks_does_not_stop_the_finding_of_a_hung_step(world):
    import asyncio
    import threading
    found = world(fake=lambda engine, ref: Outcome(Wait("idle"), None, "", retry=False))
    found.world.labels[1] = "backlog"
    found.block("alpha", 2)
    record_event(found.core.store, "hook", "alpha", "alpha#2", {}, found.clock())
    found.tick()
    found.advance(found.core.value("core.step_timeout"))
    gate, stop = threading.Event(), threading.Event()
    entered = threading.Event()

    def stuck(now):
        entered.set()
        gate.wait(10)
    found.core.harvest = stuck

    seen = []

    def watch():
        entered.wait(10)
        for _ in range(100):
            if found.core.flights["alpha#2"].hung:
                break
            time.sleep(0.01)
        seen.append(found.core.flights["alpha#2"].hung)
        gate.set()
        stop.set()

    watcher = threading.Thread(target=watch)
    watcher.start()
    try:
        asyncio.run(found.core.serve(stop))
        watcher.join(10)
        assert seen == [True], "the hung step is found while a turn is stuck in an outside call"
    finally:
        found.release("alpha", 2)


# ---- the front door and the duties of the loop

def test_a_stop_or_an_answer_of_a_pulled_task_is_carried_on_and_a_stop_of_another_repository_is_not(world):
    found = world(fake=lambda engine, ref: Outcome(Wait("idle"), None, "", retry=False))
    settle_turns(found, 1)
    record_event(found.core.store, "stop", "alpha", "alpha#1", {}, found.clock())
    record_event(found.core.store, "answered", "alpha", "alpha#2", {}, found.clock())
    record_event(found.core.store, "hook", "alpha", "alpha#3", {}, found.clock())
    record_event(found.core.store, "stop", "elsewhere", "elsewhere#1", {}, found.clock())
    found.core.read_events(found.clock())
    assert found.core.rounds == {"alpha#1", "alpha#2"}


def test_the_core_exits_to_start_again_when_the_checkout_moved_and_no_step_is_in_flight(world):
    found = world()
    found.core.started_at = "an older commit"
    found.core.checkout.head = lambda: "a newer commit"
    found.core.look_at_code(found.clock())
    assert found.core.exit_code == 75 and found.core.moved_to == "a newer commit"


def test_the_core_waits_for_a_step_in_flight_until_update_wait_has_passed(world):
    found = world()
    found.core.started_at = "an older commit"
    found.core.checkout.head = lambda: "a newer commit"
    found.core.flights["alpha#1"] = object()
    found.core.look_at_code(found.clock())
    assert found.core.exit_code is None and found.core.moved_to == "a newer commit"
    found.core.look_at_code(found.clock() + found.core.value("daemon.update_wait") + 1)
    assert found.core.exit_code == 75
    found.core.flights.clear()


def test_a_journal_that_is_not_migrated_holds_its_task_and_the_rest_go_on(world):
    found = world()
    found.core.unmigrated["alpha"] = {"alpha#1": "unreadable"}
    assert found.core.held_unmigrated("alpha#1") and not found.core.held_unmigrated("alpha#2")
    found.core.unmigrated["alpha"] = None
    assert found.core.held_unmigrated("alpha#2"), "no one journal to blame: the whole repository waits"
    del found.core.unmigrated["alpha"]
    assert not found.core.held_unmigrated("alpha#1")


def test_a_raised_step_names_the_engine_it_ran_on(world):
    found = world(fake=raises)
    settle_turns(found, 2)
    errors = [e for e in Journal("alpha", 1, found.state).read() if e.get("error") == "worker"]
    assert found.core.started_at and errors[0]["engine"] == found.core.started_at


class Limited(Exception):
    reason, write = "rate_limited", False


def test_a_rate_limited_step_waits_for_the_reset_of_the_limit(world, monkeypatch):
    found = world(fake=raises)
    settle_turns(found, 1)
    core, now = found.core, found.clock()
    flight = SimpleNamespace(ref=refs.of_name(core.loaded, "alpha", "1"), lease=SimpleNamespace(reference="alpha#1"), engine=core.engine("alpha"))
    monkeypatch.setattr(github.STATS, "reset", now + 1234)
    error = Limited("403")
    error.failed_step = ("worker", "")
    assert core.failed(flight, error, now).retry_at == now + 1234


def test_a_task_with_an_open_question_is_not_stepped_and_waits_ready_for_no_slot(world):
    found = world()
    Journal("alpha", 1, found.state).append({"asked": "worker: forbidden word", "token": "guard", "options": {}, "head": "h1", "source": "guard"})
    settle_turns(found, 2)
    assert found.core_steps("alpha") == []
    assert found.core.store.ready() == [], "an answer is an event that makes it ready again"


class Silent(Exception):
    reason, write, source = "transient", False, "fake"


AT = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)


def pass_core(tmp_path):
    core = core_of(tmp_path)
    core.cache["alpha"].state = core.state      # the state folder a real engine writes its problems in
    return core


def silent_core(tmp_path, monkeypatch):
    """A core never started whose tracker answers no read of its queue until `down` is emptied."""
    core, down = pass_core(tmp_path), [True]
    core.pool = core_driver.Inline()      # it keeps what a pass raised for the turn that records it
    tracker = core.cache["alpha"].tracker

    def queue(answered=tracker.queue):
        if down:
            raise Silent("no route to the tracker")
        return answered()
    monkeypatch.setattr(tracker, "queue", queue)
    for source in (tracker, core.cache["alpha"].host):      # what a pass that gets through asks beside the queue
        source.me, source.queue_candidates, source.mentions = lambda: "me", list, lambda me, since: []
    return core, down


def one_pass(core):
    """The next discovery pass: begun on the first turn, recorded on the second (the pool of `core` runs it in `submit`)."""
    core.now[0] += INTERVAL
    core.run_passes(core.now[0])
    core.run_passes(core.now[0])


def inbox_rows(core):
    core.show_problems(core.now[0])
    return [item.title for item in inbox.problem_items(core.state, "inbox")]


def test_a_tracker_that_does_not_answer_is_told_when_no_task_waits(tmp_path, monkeypatch):
    core, down = silent_core(tmp_path, monkeypatch)
    one_pass(core)
    [problem] = problems.open_problems(core.state)
    assert problem.reason == "does not answer: no route to the tracker" and problem.tasks == ()
    assert inbox_rows(core) == [], "`sources.<service>.show` delays the inbox"
    core.now[0] += core.loaded_of("alpha").source_value("fake", "show")["inbox"]
    assert inbox_rows(core) == ["fake"]
    down.clear()
    one_pass(core)
    assert problems.open_problems(core.state) == [] and inbox_rows(core) == []


def raising(error):
    def call(*args):
        raise error
    return call


@pytest.mark.parametrize("later", ["the queue is not kept", "the facts are not kept", "the host does not answer"])
def test_a_tracker_that_answered_closes_its_problem_though_the_pass_fails_later(tmp_path, monkeypatch, later):
    core, down = silent_core(tmp_path, monkeypatch)
    one_pass(core)
    if later == "the host does not answer":      # its error names the same service as the tracker's
        monkeypatch.setattr(core.cache["alpha"].host, "open_prs", raising(Silent("the host is away")))
    else:
        step = "keep_queue" if later == "the queue is not kept" else "record_facts"
        monkeypatch.setattr(core, step, raising(RuntimeError(later)))
    one_pass(core)
    assert problems.open_problems(core.state), "nothing answered"
    down.clear()
    one_pass(core)
    assert "alpha" in core.failed_pass
    assert problems.open_problems(core.state) == []


def test_a_tracker_that_stops_answering_during_a_pass_is_told(tmp_path, monkeypatch):
    core, down = silent_core(tmp_path, monkeypatch)
    down.clear()
    monkeypatch.setattr(core.cache["alpha"].tracker, "mentions", raising(Silent("no route any more")))
    one_pass(core)
    [problem] = problems.open_problems(core.state)
    assert problem.reason == "does not answer: no route any more"


@pytest.mark.parametrize("error", [RuntimeError("a bug"), Silent("the host is away")])
def test_a_pass_that_fails_before_the_tracker_is_asked_says_nothing_of_it(tmp_path, monkeypatch, error):
    core, down = silent_core(tmp_path, monkeypatch)
    one_pass(core)
    [before] = problems.open_problems(core.state)
    monkeypatch.setattr(core, "discover", raising(error))
    core.listened.clear()
    one_pass(core)
    assert problems.open_problems(core.state) == [before]


def test_a_step_that_gets_through_does_not_answer_the_passes_without_an_answer():
    problem = rules.missed(None, "k", "fake", "down", "alpha", AT, 0)
    problem = rules.missed(problem, "k", "fake", "down", "beta", AT, 0)
    shared = rules.met(problem, "k", "service", "fake", "down", "alpha#1", AT, 0)
    assert shared.since == AT and shared.waiting == ("alpha#1",), "one problem for the passes and the task"
    for over in (rules.passed(shared, "alpha#1", AT), rules.left(shared, "alpha#1", AT)):
        assert over.open and over.waiting == () and over.unread == ("alpha", "beta")
    half = rules.heard(rules.passed(shared, "alpha#1", AT), "alpha", AT)
    assert half.open and half.unread == ("beta",)
    assert not rules.heard(half, "beta", AT).open


@pytest.mark.parametrize("place, seconds", [("queue", 10), ("inbox", 20), ("telegram", 30)])
def test_the_problem_of_a_pass_is_shown_where_and_when_its_table_says(place, seconds):
    table = {"queue": 10, "inbox": 20, "telegram": 30}
    problem = rules.missed(None, "k", "fake", "down", "alpha", AT, 0)
    assert not rules.visible(rules.due(problem, table, AT + timedelta(seconds=seconds - 1)), place)
    shown = rules.due(problem, table, AT + timedelta(seconds=seconds))
    assert [p for p in rules.PLACES if rules.visible(shown, p)] == [p for p in rules.PLACES if table[p] <= seconds]


def test_the_problem_of_a_pass_goes_with_its_repository(tmp_path):
    cases.missed(problems.File(tmp_path), "k", "fake", "down", "alpha", AT, 0)
    problems.keep_served(tmp_path, {"alpha"}, AT)
    assert problems.open_problems(tmp_path)
    problems.keep_served(tmp_path, set(), AT)
    assert problems.open_problems(tmp_path) == []


def test_a_tracker_that_answered_closes_its_problem_though_a_limit_ends_the_pass(tmp_path, monkeypatch):
    core, down = silent_core(tmp_path, monkeypatch)
    one_pass(core)
    down.clear()
    monkeypatch.setattr(core.cache["alpha"].host, "open_prs", raising(RateLimited("host", AT.timestamp())))
    one_pass(core)
    assert "alpha" in core.busy_until, "the limit ended the pass with no discovery"
    assert problems.open_problems(core.state) == []


def test_a_pass_that_does_not_ask_the_tracker_leaves_its_problem_open(tmp_path):
    core = pass_core(tmp_path)
    cases.missed(problems.File(core.state), "k", "fake", "down", "alpha", AT, 0)
    core.listened["alpha"] = Listened(core.cache["alpha"].tracker)
    core.note_pass("alpha", AT.timestamp())
    assert [problem.key for problem in problems.open_problems(core.state)] == ["k"]


def test_a_list_method_the_tracker_names_is_listened_to():
    error = Silent("no route")
    tracker = SimpleNamespace(lists=lambda: [("board", ())], board=raising(error), own=lambda: 1)
    listened = Listened(tracker)
    assert listened.own() == 1 and not listened.answered, "a method of the adapter's own is no request"
    with pytest.raises(Silent):
        listened.board()
    assert listened.failed is error
    tracker.board = lambda: []
    assert listened.board() == [] and listened.answered


def test_a_task_that_left_the_queue_before_it_was_begun_is_not_begun(tmp_path):
    core = core_of(tmp_path)      # never started: its passes are given to it, and its store is all that is read
    a, b = "alpha#1", "alpha#2"

    def passed(*listed):
        """A pass that lists `listed` is harvested; it also read a fact that `b` waited for."""
        done = Future()
        done.set_result(([(refs.parse(core.engine("alpha").loaded, one), "v") for one in listed], {}, [(b, "changed")]))
        core.passing["alpha"], core.next_pass["alpha"] = done, core.now[0] + INTERVAL
        core.run_passes(core.now[0])

    def ready():
        return sorted(row.reference for row in core.store.ready())

    passed(a, b)
    assert ready() == [a, b]
    Journal("alpha", 1, core.state).append({"step": "setup", "result": "ok", "source": "engine"})      # `a` is begun
    passed()
    assert ready() == [a], "a task already begun goes on"
    record_event(core.store, "hook", "alpha", b, {}, core.now[0])
    record_event(core.store, "settings", "alpha", None, {}, core.now[0])
    assert ready() == [a], "no event makes a task that left ready"
    passed(b)
    assert ready() == [a, b], "back with the same version: ready as any other"


@pytest.mark.parametrize("listed, starts_from, begun, left", [
    (False, "tracker queue", False, True),
    (False, "epics", False, True),
    (True, "tracker queue", False, False),
    (False, "tracker queue", True, False),
    (False, "our PRs", False, False),
], ids=["removed", "removed with its epic", "still listed", "begun", "not from the queue"])
def test_which_tasks_leave_the_queue(listed, starts_from, begun, left):
    assert leaves_queue(listed, starts_from, begun) is left


@pytest.mark.parametrize("starts_from, read", [
    ("tracker queue", True),
    ("epics", True),
    ("our PRs", False),
], ids=["tracker queue", "epics", "not from the queue"])
def test_which_sources_need_the_queue_read_before_a_start(starts_from, read):
    assert reads_queue_before_start(starts_from) is read


@pytest.mark.parametrize("starts_from, listed, left, asked", [
    ("tracker queue", False, True, 1),
    ("epics", False, True, 1),
    ("tracker queue", True, False, 1),
    ("our PRs", False, False, 0),
], ids=["removed", "removed with its epic", "still listed", "not from the queue: no read"])
def test_the_queue_is_read_before_a_start_only_for_a_task_of_the_queue(starts_from, listed, left, asked):
    reads = []
    assert left_before_start(starts_from, lambda: reads.append(1) or listed) is left
    assert len(reads) == asked


def core_with_a_ready_task(tmp_path):
    """A core that is never started, where a pass has made `alpha#1` ready. `core.listed` is the tracker's queue as it is now, `core.made`
    the tasks a step was made of."""
    core = core_of(tmp_path, '[queue]\nmode = "always"\n')
    core.executor, core.listed, core.made = Executor("m", 1), [1], []

    def queue():
        core.calls.append("queue")
        return [QueueEntry("task", task=Task(n, f"task {n}", "open", "queue", "", "", subtasks=0)) for n in core.listed]

    def step(engine, ref):
        core.made.append(ref.text())
        return Outcome(Wait("none"), None, "", retry=False)

    tracker = core.engine("alpha").tracker
    tracker.queue, tracker.blockers, core.step = queue, lambda number: [], step
    with core.store.transaction() as tx:
        tx.put_ref("alpha#1", "alpha", "task", False)
    record_event(core.store, "read", "alpha", "alpha#1", {}, core.now[0])
    return core


def turn(core):
    core.dispatch(core.now[0])
    core.harvest(core.now[0])


def test_a_task_removed_after_the_last_pass_is_not_begun_when_a_slot_is_free(tmp_path):
    core = core_with_a_ready_task(tmp_path)
    core.listed = []      # removed: no pass has run since
    turn(core)
    assert core.made == []
    assert core.store.ready() == [] and core.store.lease("alpha#1") is None
    with core.store.transaction() as tx:
        assert tx.left("alpha#1"), "a pass that finds it again makes it ready"


def test_a_task_still_in_the_queue_is_begun(tmp_path):
    core = core_with_a_ready_task(tmp_path)
    turn(core)
    assert core.made == ["alpha#1"] and core.calls.count("queue") == 1


def test_a_task_that_came_back_to_the_queue_is_begun(tmp_path):
    core = core_with_a_ready_task(tmp_path)
    core.listed = []
    turn(core)
    assert core.made == []
    core.listed = [1]
    found(core.store, "alpha", [("alpha#1", "task", False)], core.now[0])      # a pass lists it again
    turn(core)
    assert core.made == ["alpha#1"]


def test_a_begun_task_is_stepped_without_a_read_of_the_queue(tmp_path):
    core = core_with_a_ready_task(tmp_path)
    Journal("alpha", 1, core.state).append({"step": "setup", "result": "ok", "source": "engine"})
    core.listed = []
    turn(core)
    assert core.made == ["alpha#1"] and "queue" not in core.calls


def test_a_task_is_not_begun_while_the_queue_does_not_answer(tmp_path):
    core = core_with_a_ready_task(tmp_path)

    def down():
        raise OSError("no answer")

    core.engine("alpha").tracker.queue, core.pool = down, Threaded()
    turn(core)
    assert core.made == [] and core.store.lease("alpha#1") is None
    assert [row.reference for row in core.store.ready(core.now[0] + INTERVAL)] == ["alpha#1"], "tried again"


def test_a_runner_gives_back_a_task_that_left_the_queue(tmp_path):
    core = core_with_a_ready_task(tmp_path)
    core.listed, sent = [], []
    core.remote = lambda what, body: sent.append((what, body))
    lease = Lease("alpha#1", core.executor, NO_GENERATION, core.now[0], core.now[0] + 60)
    with core.store.transaction() as tx:
        tx.put_lease(lease)
    core.start_step(lease, core.now[0])
    core.harvest(core.now[0])
    assert core.made == []
    assert [(what, body["outcome"]["retry_at"]) for what, body in sent] == [("done", core.now[0] + INTERVAL)], "the hub looks again"
    assert core.store.lease("alpha#1") is None
