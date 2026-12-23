"""Steps of `product/task-workflow/steps.feature` for a task worked one step per run: the task's body carries a plan, the fake worker commits, and the
rerun command answers for the `Green:` ids. The fake git keeps no history of its own here: the steps record, per branch, the commits in the order they
were made, so that `contains` says what a branch's head holds (a restart drops the branch and its commits, as the real cleanup does)."""
import re
import shlex

from pytest_bdd import given, parsers, then, when

from vataga.engine import application, daemon
from tests.product.steps.task_base_failure_steps import RERUN
from tests.product.steps.role_failed_steps import script
from tests.product.steps.workflow_steps import REFERENCE, ctx_of, journal, settings_of

REVIEW_CHANGE = ("no_go", {"findings": [{"severity": "must", "summary": "handle the empty list", "file": "a.py", "line": 1}]})


def body_of(count, name="Goal"):
    """A task body whose plan has `count` steps; step n is shown by `tests/test_step<n>.py::test_<n>`."""
    steps = "".join(f"{n}. {name} {n}\n   Files: a{n}.py\n   Green: {test_of(n)}\n" for n in range(1, count + 1))
    return f"A card.\n\n## Steps\n{steps}"


def test_of(number):
    return f"tests/test_step{number}.py::test_{number}"


def worker_starts(scene):
    return [entry for entry in journal(scene.ctx).read() if entry.get("started") == "worker" and entry.get("runs") == "agent"]


def worker_prompts(scene):
    return [prompt for role, subject, prompt in scene.ctx.engine.agent.prompts if (role, subject) == ("worker", 1)]


@given(parsers.parse("task 1 has a plan of {count:d} steps"))
def _plan(scene, count):
    ctx_of(scene).world.task_bodies[1] = body_of(count)


@given(parsers.parse('a model rule removes "{model}" when the size is not "{size}"'))
def _sized_rule(scene, model, size):
    settings_of(ctx_of(scene), f'[model_rules.small_only]\nwhen = "size != \'{size}\'"\naction = "remove"\nmodels = ["{model}"]\nroles = ["worker"]\n')


@given(parsers.parse('task 1 has the label "{label}" and a plan of {count:d} steps, the second of size "{size}"'))
def _labelled_plan(scene, label, count, size):
    world = ctx_of(scene).world
    world.task_labels[1] = (label,)
    world.task_bodies[1] = body_of(count).replace(f"Green: {test_of(2)}\n", f"Green: {test_of(2)}\n   Size: {size}\n")


@given("task 1 has a plan whose second step has no test")
def _unreadable(scene):
    ctx_of(scene).world.task_bodies[1] = f"A card.\n\n## Steps\n1. One\n   Green: {test_of(1)}\n2. Two\n   Files: b.py\n"


def keeping_history(scene):
    """The world's git answers `contains` by the commits each branch got, in order; a removed branch loses them."""
    ctx = ctx_of(scene)
    if hasattr(scene, "lineage"):
        return
    scene.lineage = lineage = {}
    git, world = ctx.engine.git, ctx.world
    push, remove = git.push, git.remove

    def contains(ancestor, head, fetch=False):
        return ancestor == head or any(head in made and ancestor in made[:made.index(head) + 1] for made in lineage.values())

    def pushed(folder, expected_remote_head):
        found = push(folder, expected_remote_head)
        branch = world.worktrees.get(str(folder))
        lineage.setdefault(branch, []).append(world.remote[branch])       # the same commits, under the fake's name for the pushed head
        return found

    def removed(branch, folder):
        remove(branch, folder)
        if branch is not None:
            lineage.pop(branch, None)
            world.made.pop(branch, None)
    git.contains, git.push, git.remove = contains, pushed, removed


def committing(scene, but_not=()):
    """Every run of the worker commits on the branch (the fake agent's `done` already made the commit), except the runs `but_not`."""
    keeping_history(scene)
    ctx = ctx_of(scene)

    def act(folder, run):
        branch = ctx.world.worktrees[str(folder)]
        if run in but_not:
            ctx.world.made.pop(branch, None)
        else:
            scene.lineage.setdefault(branch, []).append(ctx.world.made[branch])
    ctx.engine.agent.acts.setdefault(("worker", 1), []).append(act)


@given("the worker of task 1 commits each step it is given")
def _commits(scene):
    committing(scene)
    if scene.ctx.world.command_run is not None:      # the checks run their commands: the rerun of a step's tests reports them passed
        with_passing_reruns(scene)


@given("the worker of task 1 finishes without a commit in its first run and commits each step it is given after")
def _commits_from_second(scene):
    committing(scene, but_not=(0,))


@given("the worker of task 1 finishes")
def _finishes(scene):
    script(scene, "worker", ("done", {}))


@given(parsers.re(r"the tests of step 1 of task 1 fail after its first (?P<runs>run|2 runs) and pass after its (?P<then>second|third)"))
def _fail_first(scene, runs, then):
    failing = 1 if runs == "run" else 2
    ctx = ctx_of(scene)
    before = ctx.world.command_run

    def command(folder, text):
        if not text.startswith(RERUN):
            return before(folder, text) if before else (0, "")
        tests = shlex.split(text)[2:]
        failed = [test for test in tests if test == test_of(1) and ctx.engine.agent.runs("worker", 1) <= failing]
        return int(bool(failed)), "".join(f"FAILED {test} - boom\n" if test in failed else f"PASSED {test}\n" for test in tests)
    ctx.world.command_run = command
    scene.reruns_set = True


def passing_reruns(scene):
    """The rerun command reports every test it is given as passed, unless a step of the scenario says otherwise."""
    ctx = ctx_of(scene)
    before = ctx.world.command_run

    def command(folder, text):
        if text.startswith(RERUN):
            return 0, "".join(f"PASSED {test}\n" for test in shlex.split(text)[2:])
        return before(folder, text) if before else (0, "")
    ctx.world.command_run = command


@given("the reviewer of task 1 asks for a change in its first review and answers \"go\" in its second")
def _review_once(scene):
    script(scene, "reviewer", REVIEW_CHANGE, ("go", {}))


def step_until_started(scene, number):
    """Step task 1 until the worker has started the run of step `number` (its result is not recorded yet)."""
    for _ in range(80):
        application.step_task(scene.ctx, REFERENCE)
        starts = worker_starts(scene)
        if starts and starts[-1].get("plan_step") == number:
            return
    raise AssertionError(f"step {number} was not started: {[entry.get('plan_step') for entry in worker_starts(scene)]}")


def with_passing_reruns(scene):
    if not getattr(scene, "reruns_set", False):
        scene.reruns_set = True
        passing_reruns(scene)


@given(parsers.parse("the engine stepped task 1 until step {number:d} of its worker was started"))
def _stepped_until(scene, number):
    with_passing_reruns(scene)
    step_until_started(scene, number)
    application.step_task(scene.ctx, REFERENCE)      # its result is recorded: the daemon is between steps, and no worker runs


@when("the daemon is restarted")
def _restarted_daemon(scene):
    ctx = scene.ctx
    ctx.daemon = daemon.Daemon(ctx.folder / "machine.toml", state=ctx.folder / "state", connect=lambda loaded, name: ctx.engine, log=ctx.log.append)
    ctx.daemon.poll()


@when(parsers.parse("the plan of task 1 is changed to {count:d} other steps"))
def _changed(scene, count):
    scene.ctx.world.task_bodies[1] = body_of(count, name="Another goal")


# ---- what the runs were given

def steps_of(phrase):
    """`[1, 2, None]` of "1, 2 and none"."""
    return [None if word == "none" else int(word) for word in re.split(r", | and ", phrase)]


@then(parsers.re(r"the runs of the worker of task 1 were given the steps (?P<phrase>[\d, and none]+)$"))
def _given_steps(scene, phrase):
    assert [entry.get("plan_step") for entry in worker_starts(scene)] == steps_of(phrase)


@then(parsers.re(r"the runs of the worker of task 1 after the restart were given the steps (?P<phrase>[\d, and]+)$"))
def _given_after(scene, phrase):
    entries = journal(scene.ctx).read()
    restart = max(i for i, entry in enumerate(entries) if entry.get("restart"))
    assert [e.get("plan_step") for e in entries[restart:] if e.get("started") == "worker" and e.get("runs") == "agent"] == steps_of(phrase)


@then(parsers.parse('the run of the worker of task 1 given step {number:d} was on "{model}"'))
def _step_on(scene, number, model):
    starts = [(entry.get("plan_step"), entry["model"]) for entry in worker_starts(scene)]
    assert [found for step, found in starts if step == number] == [model], starts


@then("the journal of task 1 notes once that its plan was not read")
def _noted(scene):
    notes = [entry["note"] for entry in journal(scene.ctx).read() if "note" in entry and "plan was not read" in entry["note"]]
    assert len(notes) == 1 and "step 2" in notes[0], notes


@then("the second run of the worker of task 1 was given the failed tests of step 1")
def _failed_tests(scene):
    second = worker_prompts(scene)[1]
    assert f"{test_of(1)}: FAILED" in second and "boom" in second


@then('the journal of task 1 notes "no rerun command" for each step')
def _no_rerun(scene):
    found = [e for e in journal(scene.ctx).read() if e.get("step") == "step tests" and "result" in e]
    assert [(e["result"], e["data"].get("note")) for e in found] == [("passed", "no rerun command")] * 2
