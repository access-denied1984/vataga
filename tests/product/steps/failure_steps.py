"""Steps of the `@task-1422` scenarios of `product/task-workflow/step-failed.feature`: what a condition reads of a step that failed."""
from dataclasses import replace

from pytest_bdd import given, parsers, then

from vataga.engine import interpret, run
from vataga.engine.journal import Journal
from tests.product.steps.core_steps import quiet
from tests.product.update_world import UpdateWorld
from tests.product.world import build

HOW = {"raises": "error", "is refused": "aborted", "is lost": "aborted", "meets a transient error of the code host": "waiting"}


class Unanswered(Exception):
    """A transient error of the code host, as `run.service_error` knows one."""
    reason, write = "transient", False


@given("the core serves the repository")
def _core_serves(scene):
    scene.update = UpdateWorld(scene.tmp, repositories=("alpha",), pulled=("alpha",))


def in_the_journal(scene, merged_after):
    """Three raises of "open PR" as the daemon journals them, "merge base" passing after the first `merged_after` of them."""
    _world, engine = build(scene.tmp)
    journal = Journal(engine.repository, "1", engine.state)
    for number in range(3):
        journal.append({"error": "open PR", "reason": "boom", "source": "daemon"})
        if number < merged_after:
            journal.append({"step": "merge base", "result": "ok", "head": None, "source": "engine"})
    scene.failed = engine


@given('the step "open PR" of task 1 raised 3 times and "merge base" passed after each of the first two')
def _passed_after_two(scene):
    in_the_journal(scene, 2)


@given('the step "open PR" of task 1 raised 3 times and "merge base" passed after each of them')
def _passed_after_each(scene):
    in_the_journal(scene, 3)


@given(parsers.re(r'the step "(?P<step>[^"]+)" of task 1 (?P<fails>raises|is refused|is lost|meets a transient error of the code host) 3 times in a row'))
def _fails_in_the_core(scene, monkeypatch, step, fails):
    """The core of the world of "the core serves the repository" steps task 1, the step failing each time it runs."""
    world = scene.update
    engine = world.engine("alpha")
    if fails == "is lost":
        start = world.agent.start

        def lost(spec, handle=None, **kwargs):
            start(spec, handle, **kwargs)
            world.agent.results[handle] = {"verdict": "lost", "data": {"reason": "process gone"}, "session": "s",
                                           "failure": {"kind": "lost", "scope": None, "retry_after": None, "stage": None, "detail": "process gone"}}
            world.agent.finish(handle)
            return handle
        monkeypatch.setattr(world.agent, "start", lost)
        monkeypatch.setattr(world.agent, "lost", lambda handle: "process gone")
    elif fails == "is refused":
        monkeypatch.setitem(run.ACTIONS, step, replace(run.ACTIONS[step], run=lambda ctx, name: run.Aborted("refused by the code host")))
    else:
        error = Unanswered("502") if fails.startswith("meets") else RuntimeError("boom")

        def raises(*args):
            raise error
        monkeypatch.setattr(engine.git, step, raises)
    journal = Journal("alpha", "1", world.state)
    key = HOW[fails]

    def failed():
        for role, _number, handle in world.agent.starts:      # every run that was not made to fail ends
            if fails != "is lost":
                world.agent.finish(handle)
        return sum(entry.get(key) == step for entry in journal.read()) >= 3
    for _ in range(100):
        world.advance(2)
        world.tick()
        quiet(world)
        if failed():
            break
    assert sum(entry.get(key) == step for entry in journal.read()) == 3
    scene.failed = engine


@then(parsers.parse('the condition "{condition}" holds for task 1'))
def _holds(scene, condition):
    engine = getattr(scene, "failed", None) or scene.ctx.engine      # `run_ended_steps` has the engine of its context
    ref = run.refs.of_name(engine.loaded, engine.repository, "1")
    journal = Journal(engine.repository, "1", engine.state)
    entries = journal.read()
    flow = run.flow_of(engine, ref, entries, journal)
    facts = run.read(engine, ref, entries)
    assert interpret.condition(flow.scheme, condition, facts, entries, flow.live), entries
