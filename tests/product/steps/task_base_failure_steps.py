"""Steps of product/task-workflow/base-failure.feature: the check command and its rerun command are fakes over the shared world (`World.command_run`).

The check command of a task prints a failed test per line and exits 1 while the task's tests fail; the rerun command reports one outcome per
test it is given, as the world says for the head (the task's worktree) and for the base (a detached worktree `<folder>-base`, made at the ref
`World.detached` names). `scene` comes from conftest.

The module is named so that it is imported after `rules_steps.py`: its step "the engine steps task 2 until it waits" is a plain text that the
regex step of that module also matches, and the step imported last wins.
"""
import re
import shlex
from dataclasses import replace
from types import SimpleNamespace

from pytest_bdd import given, parsers, then, when

from tests.product.steps.workflow_steps import REPOSITORY, ctx_of, journal, running, settings_of, step_until_it_waits
from vataga.engine import findings
from vataga.engine.journal import Journal
from vataga.engine.ports import Pr

CHECK, RERUN = "make check", "make rerun"
COMMANDS = f'checks_from = "command"\ncheck = "{CHECK}"\n'
RERUN_SETTING = f'rerun = "{RERUN} {{tests}}"\n'


def branch(n):
    return f"feat/sp-{n}/task-{n}"


def state(scene):
    """What the steps tell the fake commands: {task: failed tests of its check command}, the outcomes the reruns report."""
    if not hasattr(scene, "base_failure"):
        scene.base_failure = SimpleNamespace(fails={}, printed={}, head={}, base={}, base_at={}, setup_fails=False, last=[])
    return scene.base_failure


def task_of(folder):
    found = re.search(r"sp-(\d+)(?:-r\d+)?(?:-base)?$", folder)
    return int(found.group(1)) if found else None


def report(test, outcome):
    return {"passed": f"PASSED {test}\n", "failed": f"FAILED {test} - boom\n", "skipped": "SKIPPED [1] tests/a.py:3: not today\n"}.get(outcome, "")


def command_of(scene):
    """The fake command run of the world: what `make check` and `make rerun <tests>` print and exit with in a folder."""
    said = state(scene)

    def run(folder, command):
        task, on_base = task_of(folder), folder.endswith("-base")
        if command.startswith(RERUN):
            if on_base and said.setup_fails:
                return 1, ""
            tests = shlex.split(command)[2:]
            ref = next((ref for ref in said.base_at if scene.ctx.world.detached.get(folder, "").endswith(ref)), None)
            outcomes = {test: (said.base_at[ref].get(test, "passed") if ref else said.base.get(test, "passed")) if on_base
                        else said.head.get(test, "failed") for test in tests}
            return int("failed" in outcomes.values()), "".join(report(test, outcome) for test, outcome in outcomes.items())
        if task in said.printed:
            return said.printed[task]
        tests = said.fails.get(task, [])
        return (1, "".join(report(test, "failed") for test in tests) + f"{len(tests)} failed\n") if tests else (0, "")
    return run


def prepared(scene):
    ctx = ctx_of(scene)
    ctx.world.command_run = command_of(scene)
    return ctx


@given("the checks of the repository run its check command, and its rerun command")
def _with_rerun(scene):
    settings_of(ctx_of(scene), COMMANDS + RERUN_SETTING)
    prepared(scene)


@given(parsers.parse('the test "{test}" fails in the check command of task {task:d}'))
def _one_fails(scene, test, task):
    prepared(scene)
    state(scene).fails[task] = [test]
    state(scene).last = [test]


@given(parsers.parse('the tests "{first}" and "{second}" fail in the check command of task {task:d}'))
def _two_fail(scene, first, second, task):
    prepared(scene)
    state(scene).fails[task] = [first, second]
    state(scene).last = [first, second]


@given(parsers.parse('the repository\'s checks.rerun_max is {limit:d} and the tests "{first}" and "{second}" fail in the check command of task {task:d}'))
def _limited(scene, limit, first, second, task):
    settings_of(ctx_of(scene), f"[repositories.{REPOSITORY}.checks]\nrerun_max = {limit}\n")
    _two_fail(scene, first, second, task)


@given(parsers.parse('run again it is {head} on the head and {base} on the base'))
def _it(scene, head, base):
    _again(scene, state(scene).last[0], head, base)


@given(parsers.parse('run again "{test}" is {head} on the head and {base} on the base'))
def _named(scene, test, head, base):
    _again(scene, test, head, base)


def _again(scene, test, head, base):
    state(scene).head[test], state(scene).base[test] = head, base


@given(parsers.parse('task {task:d} changes "{path}"'))
def _changes(scene, task, path):
    ctx_of(scene).world.rules_head = {path: "changed by the task\n"}


@given("the check command of task 1 exits 1 and prints no failed test")
def _prints_nothing(scene):
    prepared(scene)
    state(scene).printed[1] = (1, "something went wrong\n")


@given("the check command of task 1 prints 3 failed and names 2 failed tests")
def _prints_less(scene):
    prepared(scene)
    state(scene).printed[1] = (1, "FAILED tests/a.py::t1 - x\nFAILED tests/a.py::t2 - x\n3 failed, 4 passed\n")


@given("the setup of the base of task 1 fails")
def _setup_fails(scene):
    state(scene).setup_fails = True


@given(parsers.parse('the test "{test}" fails on the target and in the check commands of tasks 1 and 2'))
def _on_target(scene, test):
    ctx = prepared(scene)
    ctx.world.blockers[2] = []
    state(scene).fails.update({1: [test], 2: [test]})
    state(scene).base_at["main"] = {test: "failed"}


@given("task 2 is stacked on task 1")
def _stacked(scene):
    world = ctx_of(scene).world
    world.prs[branch(1)] = Pr(1, "open", "head-1", "main", branch(1), "")
    world.remote[branch(1)] = "head-1"
    assert world.blockers[2] == [1]


@given(parsers.parse('the test "{test}" fails on the branch of task 1 and in the check command of task 2'))
def _on_branch(scene, test):
    prepared(scene)
    state(scene).fails[2] = [test]
    state(scene).base_at[branch(1)] = {test: "failed"}


@given("the engine stepped task 2 until it waits at its checks for the branch of task 1")
def _stepped(scene):
    _steps_two(scene)
    _waits(scene)


@when("the engine steps task 2 until it waits")
def _steps_two(scene):
    running(scene)
    step_until_it_waits(scene, f"{REPOSITORY}#2")


@when("the pull request of task 1 is merged and the test passes on the target")
def _merged(scene):
    world = ctx_of(scene).world
    world.prs[branch(1)] = replace(world.prs[branch(1)], state="merged")
    world.states[1] = "closed"
    state(scene).fails.pop(2, None)         # task 2 now holds the target, where the test passes
    state(scene).base_at.pop(branch(1), None)


def last_checks(scene, task):
    found = [entry for entry in journal(ctx_of(scene), task).read() if entry.get("step") == "checks" and "result" in entry]
    assert found, "the checks of the task have no result"
    return found[-1]


def tests_of(scene, task):
    return last_checks(scene, task)["data"]["tests"]


@then(parsers.parse('the checks of task {task:d} failed with the test "{test}" as the task\'s'))
def _failed_with(scene, task, test):
    assert last_checks(scene, task)["result"] == "failed" and tests_of(scene, task)["task"] == [test]


@then(parsers.parse('the checks of task {task:d} passed with the base failure "{test}"'))
def _passed_base(scene, task, test):
    assert last_checks(scene, task)["result"] == "passed" and tests_of(scene, task) == {"task": [], "flaky": [], "base": [test]}


@then(parsers.parse('the checks of task {task:d} passed with the flaky test "{test}"'))
def _passed_flaky(scene, task, test):
    assert last_checks(scene, task)["result"] == "passed" and tests_of(scene, task) == {"task": [], "flaky": [test], "base": []}


@then(parsers.re(r"the checks of task (?P<task>\d+) failed$"))
def _failed(scene, task):
    assert last_checks(scene, int(task))["result"] == "failed"


@then("the checks of task 2 passed")
def _passed_two(scene):
    assert last_checks(scene, 2)["result"] == "passed"


@then("no test of task 1 was run again")
def _not_again(scene):
    assert not [one for one in ctx_of(scene).world.command_log if one[1].startswith(RERUN)]


@then(parsers.parse('the second prompt of the worker of task 1 names "{test}" as a base failure'))
def _prompt(scene, test):
    prompts = [prompt for role, subject, prompt in ctx_of(scene).engine.agent.prompts if (role, subject) == ("worker", 1)]
    assert f'"base": ["{test}"]' in prompts[1]


def findings_of(scene):
    engine = ctx_of(scene).engine
    return [next(entry["finding"] for entry in Journal(REPOSITORY, ref.name(), engine.state).read() if "finding" in entry)
            for ref, _ in findings.of_command(engine, "finding", "")]


@then(parsers.parse('the repository has one finding at "{location}"'))
def _one_finding(scene, location):
    assert [one["location"] for one in findings_of(scene)] == [location]


@then("the repository has no finding")
def _no_finding(scene):
    assert findings_of(scene) == []


@then(parsers.parse('the pull request of task 1 names "{test}" as a base failure'))
def _pr_names(scene, test):
    assert f"base failure `{test}`" in ctx_of(scene).world.bodies[branch(1)]


@then("task 2 waits at its checks for the branch of task 1")
def _waits(scene):
    entries = journal(ctx_of(scene), 2).read()
    assert not [entry for entry in entries if entry.get("step") == "checks" and "result" in entry]
    waiting = [entry for entry in entries if entry.get("waiting") == "checks"]
    assert waiting and f"the base {branch(1)} fails" in waiting[-1]["reason"], [{k: v for k, v in e.items() if k not in ("at",)} for e in entries]


@then("the worker of task 2 was run 1 time")
def _worker_ran(scene):
    # Only step-failed uses this branch; earlier examples retain their assertion.
    if scene.feature == "step-failed.feature":      # the same words over the threaded world of a real daemon
        assert [(role, task) for role, task, _ in scene.update.agent.starts if (role, task) == ("worker", 2)] == [("worker", 2)]
        return
    assert ctx_of(scene).engine.agent.runs("worker", 2) == 1
