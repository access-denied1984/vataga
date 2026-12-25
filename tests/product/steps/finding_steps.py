"""Queue examples for findings, using the daemon and its controlled agent."""
import re

import pytest
from pytest_bdd import given, parsers, then, when

from tests.engine.test_daemon import Machine, REPOSITORY
from tests.engine import test_run as base
from tests.product.core_driver import over_machine
from tests.engine.test_finding_workflow import Git, Tracker
from tests.product.steps.rules_steps import plan_of, world_of
from tests.product.world import REPOSITORY as PRODUCT_REPOSITORY
from vataga import shipped
from vataga.engine import findings, inbox, refs, run, settings
from vataga.engine.journal import Journal


@given('the repository runs the workflows "task" and "finding"')
def workflows(scene):
    plan_of(scene).runs = ["task", "finding"]      # the rules' world of the plan: a step of another module that needs the world (`workflow_steps.ctx_of`) takes it from here
    scene.tmp.mkdir()
    scene.machine = Machine(scene.tmp, '[repository_defaults]\nworkflows = ["task", "finding"]\n[queue]\nparallel = 1\n')
    world = base.World(scene.tmp)
    agent = base.Agent(world, {"orchestrator": [("escalate", {"question": "What next?", "options": [{"id": "a", "label": "A"}]})]})
    def step(engine, ref):
        scene.machine.refs.append(ref.text())
        if ref.workflow == "finding":
            finding_engine = run.Engine(engine.loaded, REPOSITORY, Tracker(), base.Host(world), Git(world), agent, state=scene.machine.state, choose=base.PICK)
            return run.step(finding_engine, ref)
        scene.machine.calls.append(int(ref.id))
        return scene.machine.script(engine, int(ref.id))
    scene.machine.step = step
    scene.daemon = over_machine(scene.machine)


@given('the queue runs at most 1 agent at once')
def parallel(scene):
    assert scene.daemon.value('queue.parallel') == 1


@given('task 2 has a running agent')
def running(scene):
    scene.machine.tracker.add(2)
    scene.daemon.tick()
    assert scene.daemon.held_slots() == 1


@given('a finding at "a.py:1" was entered')
def entered(scene):
    scene.ref, _ = findings.enter(scene.machine.connect(scene.daemon.loaded, REPOSITORY), findings.make('a.py:1', 'seen', 'why'))
    scene.daemon.poll()
    assert scene.ref.text() in {reference for reference, *_ in scene.daemon.core.store.refs()}


@given('a finding at "a.py:1" waits for the owner')
def waiting(scene):
    entered(scene)
    for _ in range(30):
        scene.daemon.tick()
        if inbox.open_ask(Journal(REPOSITORY, scene.ref.name(), scene.machine.state).read()):
            break
    assert scene.ref.text() in scene.machine.refs
    assert inbox.open_ask(Journal(REPOSITORY, scene.ref.name(), scene.machine.state).read())
    assert scene.daemon.held_slots() == 0


@given('task 2 is in Now')
def task(scene):
    scene.machine.tracker.add(2)
    scene.daemon.poll()


@when('the daemon takes a step')
def tick(scene):
    (getattr(scene, "daemon", None) or world_of(scene).daemon).tick()


@then('no agent was started for the finding')
def no_finding(scene):
    assert scene.ref.text() not in scene.machine.refs


@then('an agent was started for task 2')
def task_started(scene):
    assert 2 in scene.machine.calls and scene.daemon.held_slots() == 1
    assert inbox.open_ask(Journal(REPOSITORY, scene.ref.name(), scene.machine.state).read())


# ---- the shipped settings enable the workflow finding (task 1153)

@then(parsers.cfparse('a repository with no list of its own runs the workflow "{first}"'))
def _no_list_runs(scene, first):
    """A repository with no list of its own runs what `repository_defaults.enabled_workflows` says (the shipped ones here)."""
    loaded = getattr(scene, "loaded", None)
    if loaded is None:
        loaded = settings.load(None, machine_file=base.no_skills_machine(), shipped=shipped.DIR)
    assert first in refs.enabled(loaded, REPOSITORY)


def notices_of(rest):
    """The `noticed` items a step's words name: `the line "<text>"` is a plain line; `"<seen>" and "<why>" with no location` an item with no location;
    `"<location>" with "<seen>" and "<why>"` (one or more) an item; `"<location>", "<location>" and "<location>"` items that say no more than where."""
    quoted = re.findall(r'"([^"]*)"', rest)
    if rest.startswith("the line "):
        return [quoted[0]]
    if rest.endswith(" with no location"):
        return [{"seen": quoted[0], "why": quoted[1]}]
    if ' with "' in rest:
        return [{"location": where, "seen": seen, "why": why} for where, seen, why in re.findall(r'"([^"]*)" with "([^"]*)" and "([^"]*)"', rest)]
    return [{"location": where, "seen": f"seen at {where}", "why": "it looks wrong"} for where in quoted]


def say(scene, role, number, verdict, items):
    """The role `role` of task `number` answers `verdict` with `items` as its `noticed`. The plan's world scripts the roles and the finding's
    orchestrator; the world may be made already, by a step that seeded its journals."""
    plan = plan_of(scene)
    plan.verdicts = {**(plan.verdicts or {}), ("orchestrator", "finding"): ("escalate", {"question": "What next?", "options": [{"id": "a", "label": "A"}]}),
                     (role, number): (verdict, {"noticed": items})}
    scene.ctx = world_of(scene)
    scene.ctx.engine.agent.verdicts = plan.verdicts


@given(parsers.re(r'the worker of task (?P<number>[12]) answers "done" and notices (?P<rest>.+)'))
def _worker_notifies(scene, number, rest):
    say(scene, "worker", int(number), "done", notices_of(rest))


@given(parsers.re(r'the worker and the reviewer of task 1 each notice (?P<rest>.+)'))
def _both_notice(scene, rest):
    say(scene, "worker", 1, "done", notices_of(rest))
    say(scene, "reviewer", 1, "go", notices_of(rest))


@when("the daemon steps the findings of the repository until they wait")
def _daemon_steps_findings(scene):
    ctx = world_of(scene)
    engine = ctx.engine
    found = findings.of_command(engine, "finding", "")
    if not found:       # nothing was entered, so nothing waits (the example says what it expects of that)
        return
    ref = found[0][0]
    for _ in range(60):
        ctx.daemon.poll()
        ctx.daemon.tick()
        if inbox.open_ask(Journal(PRODUCT_REPOSITORY, ref.name(), engine.state).read()):
            return
    pytest.fail("the finding did not wait in 60 daemon steps")


@then(parsers.cfparse('a finding at "{location}" was entered with task 1 as its origin'))
def _finding_entered(scene, location):
    engine = world_of(scene).engine
    found = []
    for ref, _ in findings.of_command(engine, "finding", ""):
        entries = Journal(PRODUCT_REPOSITORY, ref.name(), engine.state).read()
        if next(entry["finding"] for entry in entries if "finding" in entry)["location"] == location:
            found.append(entries)
    assert len(found) == 1, f"{len(found)} findings at {location}"
    assert findings.origin_of(found[0]) == 1


@then("the orchestrator was started for that finding")
def _orchestrator_started(scene):
    engine = world_of(scene).engine
    assert any(start[0] == "orchestrator" and start[1] == "finding" for start in engine.agent.starts)
