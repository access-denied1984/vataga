"""The rules of a task held by its failures: which interrupt is decided from the journal alone, and what a shipped scheme says."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from vataga.dispatch.domain import failures
from vataga.engine import daemon, interpret, pin, scheme as schemes
from vataga.engine.agent import RUNNING
from vataga.engine.journal import Journal
from vataga.engine.ports import Facts
from vataga.engine.settings import SettingsLive
from tests.product.update_world import UpdateWorld
from tests.product.world import LOADED

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)
SHIPPED = ("task", "task local", "epic", "epic local", "epic close", "pr review", "pr comments", "mention", "finding", "remainder")


def task():
    return LOADED.scheme("demo", "task")


def facts(commit="c1", age=0):
    return Facts(None, None, "", None, "", False, engine_commit=commit, now=(NOW + timedelta(seconds=age)).isoformat())


def raised(count, step="push", engine="c1"):
    return [{"error": step, "source": "daemon", "engine": engine, "at": NOW.isoformat()} for _ in range(count)]


def lost(count):
    return [{"aborted": "worker", "lost": True, "cause": "lost", "engine": "c1", "at": NOW.isoformat()} for _ in range(count)]


def held(entries, scheme=None, **now):
    found = interpret.held_by_journal(scheme or task(), facts(**now), entries, SettingsLive(LOADED, "demo"))
    return found.id if found else None


@pytest.mark.parametrize("entries, expected", [
    (raised(2), None),
    (raised(3), "wait for repair"),
    (lost(4), None),
    (lost(5), "wait for repair"),
    (raised(3) + [{"step": "push", "result": "ok"}], None),
    (raised(3) + [{"action": "stop", "source": "owner"}], None),
    (raised(3) + [{"stopping": [], "source": "engine"}], None),
])
def test_what_holds_a_task(entries, expected):
    assert held(entries) == expected


@pytest.mark.parametrize("now", [{"commit": "c2"}, {"age": 3600}])
def test_another_commit_and_an_hour_let_it_try_again(now):
    assert held(raised(3), **now) is None


def test_an_interrupt_that_needs_the_facts_and_comes_earlier_is_not_jumped():
    scheme = task()
    closed = next(one for one in scheme.interrupts if one.id == "closed")
    earlier = replace(scheme, interrupts=tuple(replace(one, order=-2) if one is closed else one for one in scheme.interrupts))
    assert held(raised(3), earlier) is None


@pytest.mark.parametrize("workflow", SHIPPED)
def test_every_shipped_workflow_holds_a_failing_step_first(workflow):
    scheme = LOADED.scheme("demo", workflow)
    first = sorted((one for one in scheme.interrupts if one.phase == "first"), key=lambda one: (one.order, one.id))[0]
    assert (first.id, first.to, scheme.node(first.to).recheck) == ("step fails", "wait for repair", 300)
    assert interpret.waits_out_failures(scheme)


def test_recheck_is_a_key_of_a_wait_alone():
    with pytest.raises(schemes.SchemeError, match="only a wait"):
        schemes.parse("w", {"start": "a", "nodes": {"a": {"kind": "end", "recheck": 5}}})


def test_a_node_without_recheck_stays_as_an_older_pin_holds_it():
    nodes = pin.pin_record(task())["body"]["nodes"]
    assert "recheck" not in nodes["worker"] and nodes["wait for repair"]["recheck"] == 300
    assert schemes.from_body("task", pin.pin_record(task())["body"]) == task()


def turn(world):
    """A turn of the world, then the end of all the core handed to its pool. Each turn sees the same work done, however loaded the machine is;
    the clock goes 2 seconds, so that a fact read for a step is still fresh when the step comes."""
    world.advance(2)
    world.tick()
    core = world.core
    pooled = [*core.passing.values(), *core.reading.values(), *core.jobs.values(), *(flight.future for flight in core.flights.values())]
    world.wait_until(lambda: all(future.done() for future in pooled), what="the core's pool")


def test_the_core_asks_nothing_of_a_task_its_scheme_holds(tmp_path):
    # Exercise the core seam with the journal and notice; test_what_holds_a_task tests the rule.
    world = UpdateWorld(tmp_path, pulled=("alpha",), code=False)
    try:
        engine = world.engine("alpha")

        def boom(*args):
            raise RuntimeError("boom")
        engine.git.push = boom
        journal = Journal("alpha", "1", world.state)

        def raised_three_times():
            for handle, state in list(world.agent.state.items()):
                if state == RUNNING:
                    world.agent.finish(handle)
            return sum(entry.get("error") == "push" for entry in journal.read()) >= 3
        for _ in range(300):
            turn(world)
            if raised_three_times():
                break
        assert raised_three_times()
        assert [entry["asked"] for entry in journal.read() if "asked" in entry] == []

        def told():
            return [e for e in Journal("alpha", 0, world.state).read() if str(e.get("token", "")).startswith("repair:")]
        for _ in range(300):
            turn(world)
            if told():
                break
        [notice] = told()
        [repair] = [entry for entry in journal.read() if "repair" in entry]
        assert (repair["repair"], repair["cause"]) == ("push", "error")
        assert repair["key"].startswith("RuntimeError:") and notice["token"] == f"repair:{repair['key']}"
    finally:
        world.stop()


REPAIR = {"repair": "push", "cause": "error", "key": "k", "source": "engine"}


@pytest.mark.parametrize("after, waits", [
    (raised(1), True),                                                  # a try that fails again
    ([{"step": "merge base", "result": "ok"}], True),
    ([{"step": "push", "result": "failed"}], True),                     # of a node tagged `retries`
    ([{"step": "push", "result": "ok"}], False),
    ([{"read": "push"}], False),
    ([{"action": "retry", "source": "owner"}], False),
    ([{"stopping": [], "source": "engine"}], False),
    ([{"ended": "done", "source": "engine"}], False),
])
def test_until_when_a_task_waits_for_repair(after, waits):
    assert (failures.waiting([REPAIR, *after], lambda step: True) is not None) == waits


@pytest.mark.parametrize("entry, cause, key", [
    ({"error": "push", "place": "OSError:run.push"}, "error", "OSError:run.push"),
    ({"error": "push"}, "error", "push:error"),                         # recorded with no place
    ({"aborted": "worker", "cause": "lost"}, "lost", "worker:lost"),
])
def test_the_key_of_a_cause(entry, cause, key):
    assert failures.key(entry, entry.get("error") or entry["aborted"], cause) == key


def test_the_place_of_an_error_is_the_function_of_the_engine_that_met_it():
    try:
        pin.pin_record(None)
    except AttributeError as error:
        assert daemon.error_place(error) == "AttributeError:pin.pin_record"
    assert daemon.error_place(ValueError()) == ""
