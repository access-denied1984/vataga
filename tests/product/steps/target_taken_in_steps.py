"""Steps of the examples about merges of the target into a task's branch, over a real git (`tests/product/real_git.py`): the worker of a task commits
in its worktree, somebody else delivers into `main` of `origin`, and the engine's own `Git` adapter merges and pushes. `scene` comes from conftest."""
from dataclasses import replace
from pathlib import Path

from pytest_bdd import given, parsers, then, when

from vataga.engine import application
from tests.product.real_git import SHARED, RealHost, Repository, commit, git
from tests.product.steps.workflow_steps import journal, serve, settings_of, step_until_it_waits
from tests.product.world import REPOSITORY

LOCAL = f'checks_from = "command"\ncheck = "make check"\nbase = "main"\nenabled_workflows = ["task local"]\n'
ALONE = "merge_without_owner = true\n"


def branch(number):
    return f"feat/sp-{number}/task-{number}"


def reference(number):
    return f"{REPOSITORY}#{number}"


def real(scene, extra="", local=False):
    """The daemon over the fake world with a real git under it; the worker of a task writes a file of its own and commits it, and finishes a merge left with conflicts."""
    scene.ctx = serve(scene.tmp, extra='base = "main"\n' + extra if not local else LOCAL)
    scene.repository, scene.local = Repository(scene.tmp), local
    scene.conflicts = False
    engine = scene.ctx.engine
    engine.git, engine.host = scene.repository.adapter, RealHost(scene.ctx.world, scene.repository)
    for number in (1, 2):
        engine.agent.acts[("worker", number)] = [lambda folder, run, number=number: work(scene, folder, run, number)]


def work(scene, folder, run, number):
    if git(folder, "diff", "--name-only", "--diff-filter=U"):
        commit(folder, SHARED, "of both\n")
    else:
        commit(folder, SHARED if scene.conflicts else f"task-{number}.txt", f"run {run} of task {number}\n")


def move(scene):
    if scene.local:
        scene.repository.move_local_target()
    else:
        scene.repository.move_target(SHARED if scene.conflicts else None)


def results(scene, step, number=1):
    return [entry for entry in journal(scene.ctx, number).read() if entry.get("step") == step and "result" in entry]


@given("task 1 is in a real git repository")
def _in_git(scene):
    real(scene)


@given('task 1 is in a real git repository, in the workflow "task local"')
def _in_git_local(scene):
    real(scene, local=True)


@given("task 1 is in a real git repository, which merges without the owner")
def _in_git_alone(scene):
    real(scene, ALONE)


@given("the target and task 1 change the same line")
def _conflicts(scene):
    scene.conflicts = True


@given("a git hook of the repository adds a file to every merge commit")
def _hook(scene):
    hook = Path(scene.repository.work) / ".git" / "hooks" / "post-merge"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\necho added > by-the-hook.txt\ngit add by-the-hook.txt\n"
                    "git update-ref HEAD $(git commit-tree $(git write-tree) -p HEAD^1 -p HEAD^2 -m merged)\n")
    hook.chmod(0o755)


@given(parsers.re(r"the target moves while the (?P<role>worker|reviewer) of task 1 runs"))
def _moves_during(scene, role):
    scene.ctx.engine.agent.effects[(role, 1, 0)] = lambda world: move(scene)


def waits_for_checks(scene, number):
    scene.ctx.world.checks_result = "pending"
    step_until_it_waits(scene, reference(number))
    assert results(scene, "rules", number) and not results(scene, "checks", number), "the task is not at its checks"


@given("task 1 waits for its checks")
def _at_its_checks(scene):
    waits_for_checks(scene, 1)


@given("task 2 is stacked on task 1 in a real git repository and waits for its checks")
def _stacked(scene):
    real(scene)
    step_until_it_waits(scene, reference(1))
    waits_for_checks(scene, 2)
    assert next(entry["data"]["base"] for entry in results(scene, "branch", 2)) == branch(1)


@given("task 1 waits for the owner's yes on its merge")
def _at_the_yes(scene):
    step_until_it_waits(scene)
    assert asked(scene) == 1


def asked(scene):
    return len([entry for entry in journal(scene.ctx).read() if str(entry.get("asked", "")).endswith(("owner yes on merge", "merge: approval"))])


@given("the code host shows no checks for a head just pushed")
def _not_yet(scene):
    scene.ctx.engine.host.appeared = False


@given("the repository's checks.appear_wait is 0")
def _no_wait(scene):
    settings_of(scene.ctx, f"[repositories.{REPOSITORY}.checks]\nappear_wait = 0\n")


@when("the target moves")
def _moves(scene):
    move(scene)


@when(parsers.parse("the checks of task {number:d} end green"))
def _green(scene, number):
    scene.ctx.world.checks_result = "passed"


@when("the repository starts to merge without the owner")
def _alone(scene):
    settings_of(scene.ctx, ALONE)


@when("the pull request of task 1 is merged into the target")
def _merged_by_hand(scene):
    host, world = scene.ctx.engine.host, scene.ctx.world
    found = host.pr_for_branch(branch(1))
    host.merge(found.number, found.head)
    world.states[1] = "closed"


@when("the pull request of task 1 is closed without a merge")
def _closed(scene):
    world = scene.ctx.world
    world.prs[branch(1)] = replace(world.prs[branch(1)], state="closed")
    world.states[1] = "closed"


@when("the owner says yes to the merge of task 1")
def _yes(scene):
    [item] = [item for item in application.list_inbox(scene.ctx) if item["ref"] == reference(1)]
    application.answer_option(scene.ctx, item["qid"], "yes", None)


@then(parsers.re(r"the reviewer of task 2 was run (?P<count>\d+) times?"))
def _reviewer_of_two(scene, count):
    assert scene.ctx.engine.agent.runs("reviewer", 2) == int(count)


@then(parsers.re(r"the branch of task 1 was pushed (?P<count>\d+) times?"))
def _pushed(scene, count):
    assert scene.repository.pushes(branch(1)) == int(count)


def holds_target(scene, head):
    folder = scene.repository.work if scene.local else scene.repository.origin
    return scene.repository.holds(head, scene.repository.head("main", folder), folder)


@then("the checks of task 1 passed on a head that holds the target")
def _checked_with_target(scene):
    last = results(scene, "checks")[-1]
    assert last["result"] == "passed" and holds_target(scene, last["head"])


@then(parsers.parse("the checks of task 1 passed on {count:d} heads"))
def _checked_heads(scene, count):
    assert len({entry["head"] for entry in results(scene, "checks") if entry["result"] == "passed"}) == count


@then("the last review of task 1 is of a head that holds the target")
def _reviewed_with_target(scene):
    last = results(scene, "reviewer")[-1]
    assert last["result"] == "go" and holds_target(scene, last["head"])


@then('the pull request of task 1 says "go" of its review')
def _body(scene):
    text = scene.ctx.world.bodies[branch(1)]
    assert text.partition("## Review\n")[2].startswith("go\n"), text


@then(parsers.parse("task {number:d} is merged into the target"))
def _merged(scene, number):
    [*_, last] = results(scene, "merge", number) or [{}]
    assert last.get("result") == "ok" and last["data"]["target"] == "main"
    assert scene.repository.holds(scene.repository.head("main"), last["head"])


@then(parsers.re(r"the owner was asked for the merge of task 1 (?P<count>\d+) times?"))
def _asked(scene, count):
    assert asked(scene) == int(count)


def about_checks(scene):
    return [item["step"] for item in application.list_inbox(scene.ctx) if item["ref"] == reference(1) and item["step"] == "checks"]


@then("the inbox holds no question about the checks of task 1")
def _no_question(scene):
    assert about_checks(scene) == []


@then("the inbox holds a question about the checks of task 1")
def _a_question(scene):
    assert about_checks(scene) == ["checks"]


@then("task 1 goes on to its pull request once its checks appear and pass")
def _goes_on(scene):
    scene.ctx.engine.host.appeared = True
    step_until_it_waits(scene)
    assert branch(1) in scene.ctx.world.prs
