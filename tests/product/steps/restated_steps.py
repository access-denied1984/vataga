"""Steps of the rule "A finding that restates a failed test of its task's checks is not entered" (`product/findings/entered-once.feature`).

The failed tests of the checks are journalled in the journal of the reference as the step `checks` leaves them (a started command run and a result
that holds the tests told apart); a role that notices something answers it from the plan of the world (`rules_steps.plan_of`). `scene` comes from conftest.
"""
import pytest
from pytest_bdd import given, parsers, then, when

from tests.product.steps.rules_steps import plan_of, world_of
from tests.product.steps.workflow_steps import REPOSITORY, journal
from vataga import shipped
from vataga.engine import application, findings
from vataga.engine.journal import Journal
from vataga.engine.ports import Comment, Pr, Thread

ESCALATE = ("escalate", {"question": "What next?", "options": [{"id": "a", "label": "A"}]})


def source_of(path, defs):
    """A file of 30 lines whose `defs` (`[(name, first line, last line)]`) are functions on those lines."""
    lines = [""] * 30
    for name, first, last in defs:
        lines[first - 1:last] = [f"def {name}():"] + ["    pass"] * (last - first)
    return "\n".join(lines) + "\n"


@given(parsers.parse('the file "{path}" defines "{first}" on lines {a:d} to {b:d} and "{second}" on lines {c:d} to {d:d}'))
def _file(scene, path, first, a, b, second, c, d):
    text = source_of(path, [(first, a, b), (second, c, d)])
    plan = plan_of(scene)
    plan.base[path] = plan.head[path] = text


def seed_checks(ctx, name, test, how, workflow="task", closed=True):
    """The journal `name` holds a step `checks` that ran a command and found `test` failing: the task's, or flaky when it passed when run again. The
    round it was in is closed by the owner's restart (`closed`): the next step of the reference begins a round of its own."""
    written = Journal(REPOSITORY, name, ctx.folder / "state", first={"workflow": workflow, "source": "engine"})
    flaky = how == "passed only when run again"
    handle = f"handle-{name}-{len(written.read())}"
    ctx.engine.command.texts[handle] = f"FAILED {test} - boom\n"       # what the command printed, kept whole as the real runner keeps it
    written.append({"started": "checks", "handle": handle, "runs": "command", "source": "engine"})
    tests = {"task": [] if flaky else [test], "flaky": [test] if flaky else [], "base": []}
    written.append({"step": "checks", "result": "passed" if flaky else "failed", "head": "head-1", "source": "engine", "data": {"exit": 1, "tests": tests}})
    if closed:
        written.append({"restart": True, "source": "owner"})


@given(parsers.re(r'the test "(?P<test>[^"]+)" (?P<how>failed|passed only when run again) in the checks of task (?P<task>\d+)$'))
def _failed_in_checks(scene, test, how, task):
    scene.ctx = world_of(scene)
    seed_checks(scene.ctx, task, test, how)


@given(parsers.re(r'the test "(?P<test>[^"]+)" failed in the checks of task (?P<task>\d+) in its first round$'))
def _failed_in_first_round(scene, test, task):
    scene.ctx = world_of(scene)
    seed_checks(scene.ctx, task, test, "failed", closed=False)


@given('the repository runs the workflows "task", "pr comments" and "finding"')
def _with_pr_comments(scene):
    plan_of(scene).extra_workflows = ["pr comments", "finding"]


@given(parsers.parse('the test "{test}" failed in the checks of the pull request {number:d} in "{workflow}"'))
def _failed_in_pr_checks(scene, test, number, workflow):
    scene.ctx = world_of(scene)
    seed_checks(scene.ctx, f"pr-{number}", test, "failed", workflow=workflow)


@given(parsers.parse('the fixer of the pull request {number:d} answers and notices "{location}" with "{seen}" and "{why}"'))
def _fixer_notices(scene, number, location, seen, why):
    plan = plan_of(scene)
    plan.verdicts = {("fixer", f"pr-{number}"): ("done", {"noticed": [{"location": location, "seen": seen, "why": why}]})}
    scene.ctx = world_of(scene)
    scene.ctx.engine.agent.verdicts = plan.verdicts
    world = scene.ctx.world
    branch = f"feat/sp-{number}/task-{number}"
    world.remote[branch] = f"head-{number}"
    world.prs[branch] = Pr(number, "open", f"head-{number}", "main", branch, f"https://pr/{number}", f"PR {number}", "me", False, REPOSITORY, "u1")
    world.threads[number] = [Thread("t1", "a.py", 3, False, (Comment("c1", "alice", "fix this", "2026-12-01T10:00:00Z", False),))]


@when(parsers.parse("the engine steps the pull request {number:d} until it waits"))
def _step_pull_request(scene, number):
    ref = f"{REPOSITORY}#pr-{number}"
    for _ in range(40):
        if not application.step_task(scene.ctx, ref)["entries"]:
            return
    pytest.fail(f"{ref} did not settle in 40 steps")


@given(parsers.parse("the owner stops task {task:d} and restarts it"))
def _stop_and_restart(scene, task):
    ref = f"{REPOSITORY}#{task}"
    application.stop_task(scene.ctx, ref)
    for _ in range(5):
        if not application.step_task(scene.ctx, ref)["entries"]:
            break
    application.restart_task(scene.ctx, ref)


@given(parsers.parse('a finding at "{location}" was entered with task 1 as its origin'))
def _entered_by_task(scene, location):
    scene.ctx = world_of(scene)
    findings.enter(scene.ctx.engine, findings.make(location, "it looks wrong", "in other words"), task=1)


@given(parsers.parse('its orchestrator answers and notices "{location}" with "{seen}" and "{why}"'))
def _orchestrator_notices(scene, location, seen, why):
    plan = plan_of(scene)
    plan.verdicts = {("orchestrator", "finding"): ("escalate", {**ESCALATE[1], "noticed": [{"location": location, "seen": seen, "why": why}]})}
    scene.ctx.engine.agent.verdicts = plan.verdicts


@when(parsers.parse('the owner adds the finding "{location}" with "{seen}" and "{why}"'))
def _owner_adds(scene, location, seen, why):
    scene.ctx = world_of(scene)
    findings.enter(scene.ctx.engine, findings.make(location, seen, why), by_owner=True)


def entered(scene):
    """`[(location, origin)]` of the findings of the repository."""
    engine = world_of(scene).engine
    found = []
    for ref, _ in findings.of_command(engine, "finding", ""):
        entries = Journal(REPOSITORY, ref.name(), engine.state).read()
        found.append((next(entry["finding"]["location"] for entry in entries if "finding" in entry), findings.origin_of(entries)))
    return found


@then("no finding was entered")
def _none_entered(scene):
    assert entered(scene) == []


@then(parsers.parse('a finding at "{location}" was entered'))
def _entered(scene, location):
    assert location in [where for where, _ in entered(scene)], entered(scene)


@then(parsers.parse('the journal of task {task:d} notes "{text}"'))
def _journal_notes(scene, task, text):
    notes = [entry["note"] for entry in journal(world_of(scene), task).read() if "note" in entry]
    assert text in notes, notes


@then("no orchestrator was started")
def _no_orchestrator(scene):
    assert [start for start in world_of(scene).engine.agent.starts if start[0] == "orchestrator"] == []


@when(parsers.parse('the shipped instructions of the role "{role}" are read'))
def _read_instructions(scene, role):
    scene.instructions = (shipped.DIR / "roles" / f"{role}.md").read_text()


@then("they say that a test that failed in the checks of the task is not noticed")
def _instructions_say(scene):
    text = " ".join(scene.instructions.split())
    assert "A test that failed in the checks of this task is not `noticed`" in text
