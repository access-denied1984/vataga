"""The rules of a task held by its failures: which interrupt is decided from the journal alone, and what a shipped scheme says."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from vataga.dispatch.domain import failures
from vataga import cli
from vataga.engine import daemon, inbox, interpret, pin, problems, replay, run, scheme as schemes
from vataga.engine.agent import RUNNING
from vataga.engine.journal import Journal
from vataga.engine.ports import Facts
from vataga.engine.settings import SettingsLive
from tests.product.update_world import UpdateWorld
from tests.engine.test_run import SCRIPT, TASK, build, journal
from tests.product.world import LOADED
from vataga.dispatch.adapters import serve as core_serve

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
    # Exercise the core seam with the journal and problem; test_what_holds_a_task tests the rule.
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
            return problems.open_problems(world.state)
        for _ in range(300):
            turn(world)
            if told():
                break
        [problem] = told()
        [repair] = [entry for entry in journal.read() if "repair" in entry]
        assert (repair["repair"], repair["cause"]) == ("push", "error")
        assert repair["key"].startswith("RuntimeError:") and (problem.key, problem.waiting) == (f"repair:{repair['key']}", ("alpha#1",))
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


def waiting_engine(tmp_path, *entries):
    engine = build(tmp_path, SCRIPT)[2]
    for entry in entries:
        journal(tmp_path).append(entry)
    return engine


def test_the_owner_s_retry_ends_the_wait_and_leaves_the_path_as_it_was(tmp_path):
    before = [{"step": "take task", "result": "ok"}, {"step": "branch", "result": "ok"}, {"step": "worker", "result": "done"},
              {"step": "reviewer", "result": "changed"}, *lost(5), {**REPAIR, "repair": "worker"}]
    engine = waiting_engine(tmp_path, *before)
    live = SettingsLive(LOADED, "demo")
    path = [(visit.node, visit.entry["result"]) for visit in replay.replay(task(), journal(tmp_path).read(), live).path]

    inbox.answer_task(engine, TASK, "retry")

    entries = journal(tmp_path).read()
    assert held(entries) is None and failures.waiting(entries, lambda step: True) is None
    assert [(visit.node, visit.entry["result"]) for visit in replay.replay(task(), entries, live).path] == path
    assert (entries[-1]["retry"], entries[-1]["source"]) == ("worker", "owner")


@pytest.mark.parametrize("entries, option", [
    ([], "retry"),                                                      # it waits for no repair
    ([*raised(3), REPAIR, {"step": "push", "result": "ok"}], "retry"),     # it waits no longer
    ([*raised(3), REPAIR], "stop"),                                     # only a retry needs no question
])
def test_an_answer_to_a_task_nothing_is_asked_of_is_refused(tmp_path, entries, option):
    engine = waiting_engine(tmp_path, *entries)
    size = len(journal(tmp_path).read())
    with pytest.raises(inbox.AnswerError, match="nothing is asked"):
        inbox.answer_task(engine, TASK, option)
    assert len(journal(tmp_path).read()) == size


@pytest.mark.parametrize("served", [True, False])
def test_engine_answer_retry_tries_a_task_that_waits_for_repair(tmp_path, monkeypatch, capsys, served):
    engine = waiting_engine(tmp_path, *raised(3), REPAIR)
    stepped = []
    monkeypatch.setattr(cli, "engine_of", lambda args: (engine, TASK))
    monkeypatch.setattr(core_serve, "running", lambda state: served)
    monkeypatch.setattr(run, "step", lambda *a: stepped.append(a))
    monkeypatch.setattr(run, "render", lambda outcome: "stepped")

    assert cli.main(["engine", "answer", TASK.text(), "retry"]) == 0

    assert journal(tmp_path).read()[-1]["retry"] == "push"
    assert len(stepped) == (0 if served else 1)                     # with a core, the core steps it
    assert ("the core moves it on" if served else "stepped") in capsys.readouterr().out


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
        assert run.error_place(error) == "AttributeError:pin.pin_record"
    assert run.error_place(ValueError()) == ""
