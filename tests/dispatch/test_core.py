"""The core's own rules over the fake world of `tests/product/update_world.py`: a step that raises, a slot, the order."""
import time
from types import SimpleNamespace

import pytest

from tests.engine.older_scheme import pin_older
from tests.product.update_world import UpdateWorld
from vataga.dispatch.application.ready import Read, record_event, yields_to_a_read
from vataga.engine import inbox, problems, refs
from vataga.engine.adapters import github
from vataga.engine.decisions import Step, Wait
from vataga.engine.journal import Journal
from vataga.engine.run import Outcome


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


def silence(found, monkeypatch):
    """The tracker answers no read of its queue until the returned function is called."""
    tracker, down = found.engine("alpha").tracker, [True]
    for name in ("queue", "queue_candidates"):
        def read(*args, real=getattr(tracker, name), **kwargs):
            if down:
                raise Silent("no route to the tracker")
            return real(*args, **kwargs)
        monkeypatch.setattr(tracker, name, read)
    return down.clear


def silent_world(world, monkeypatch):
    found = world(core=False)
    answer = silence(found, monkeypatch)
    found.start_core()
    settle_turns(found, 2)
    return found, answer


def inbox_rows(found):
    return [(item.title, item.output.splitlines()[1:]) for item in inbox.problem_items(found.state, "inbox")]


@pytest.mark.integration("git")
def test_a_tracker_that_does_not_answer_is_told_when_no_task_waits(world, monkeypatch):
    found, answer = silent_world(world, monkeypatch)
    assert found.core.store.refs("alpha") == [], "no task is begun"
    assert inbox_rows(found) == [], "`sources.<service>.show` delays the inbox"
    found.advance(found.core.loaded.source_value("fake", "show")["inbox"])
    settle_turns(found, 2)
    assert inbox_rows(found) == [("fake", [])]
    [problem] = problems.open_problems(found.state)
    assert problem.reason == "does not answer: no route to the tracker"
    answer()
    settle_turns(found, 2)
    assert problems.open_problems(found.state) == [] and inbox_rows(found) == []


@pytest.mark.integration("git")
def test_a_task_that_waits_for_the_silent_tracker_shares_its_problem(world, monkeypatch):
    found, answer = silent_world(world, monkeypatch)
    [alone] = problems.open_problems(found.state)
    problems.wait(found.state, alone.key, "service", "fake", alone.reason, "alpha#1", alone.since, 0)
    [shared] = problems.open_problems(found.state)
    assert shared.since == alone.since and shared.waiting == ("alpha#1",)
    problems.leave(found.state, "alpha#1", alone.since)
    assert [p.key for p in problems.open_problems(found.state)] == [alone.key], "the pass still gets no answer"
    answer()
    settle_turns(found, 2)
    assert problems.open_problems(found.state) == []


@pytest.mark.integration("git")
def test_the_problem_of_a_pass_goes_with_its_repository(world, monkeypatch):
    found, _ = silent_world(world, monkeypatch)
    assert problems.open_problems(found.state)
    problems.keep_served(found.state, set(), found.clock.now())
    assert problems.open_problems(found.state) == []
