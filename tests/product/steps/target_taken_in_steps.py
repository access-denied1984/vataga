"""Steps of the examples about merges of the target into a task's branch, over a real git (`tests/product/real_git.py`): the worker of a task commits
in its worktree, somebody else delivers into `main` of `origin`, and the engine's own `Git` adapter merges and pushes. `scene` comes from conftest."""
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

from pytest_bdd import given, parsers, then, when

from vataga.engine import application
from tests.product.real_git import SHARED, RealHost, Repository, commit, git
from tests.product.steps.workflow_steps import journal, serve, settings_of, step_until_it_waits
from tests.product.world import REPOSITORY

LOCAL = f'checks_from = "command"\ncheck = "make check"\nbase = "main"\nenabled_workflows = ["task local"]\n'
ALONE = "merge_without_owner = true\n"
BY_HAND = "by-hand.txt"     # the file somebody else pushes to the branch of a task


def branch(number):
    return f"feat/sp-{number}/task-{number}"


def reference(number):
    return f"{REPOSITORY}#{number}"


def real(scene, extra="", local=False):
    """The daemon over the fake world with a real git under it; the worker of a task writes a file of its own and commits it, and finishes a merge left with conflicts."""
    scene.ctx = serve(scene.tmp, extra='base = "main"\n' + extra if not local else LOCAL)
    scene.repository, scene.local = Repository(scene.tmp), local
    scene.conflicts = scene.unable = False       # `unable`: the worker leaves a merge with conflicts open
    engine = scene.ctx.engine
    engine.git, engine.host = scene.repository.adapter, RealHost(scene.ctx.world, scene.repository)
    for number in (1, 2):
        engine.agent.acts[("worker", number)] = [lambda folder, run, number=number: work(scene, folder, run, number)]
    scene.read = []         # the files the reviewer of task 1 found in its folder, one set per run
    engine.agent.acts[("reviewer", 1)] = [lambda folder, run: scene.read.append({path.name for path in Path(folder).iterdir()})]


def work(scene, folder, run, number):
    if left := git(folder, "diff", "--name-only", "--diff-filter=U"):
        if not scene.unable:
            commit(folder, left, "of both\n")
    else:
        commit(folder, SHARED if scene.conflicts else f"task-{number}.txt", f"run {run} of task {number}\n")


CONTENT = ("tree-of-git", "Auto-merging shared.txt\nCONFLICT (content): Merge conflict in shared.txt",
           "-<<<<<<< ours\n-run 0 of task 1\n-=======\n-of the target\n->>>>>>> target\n+of both")


def scripted(scene, extra=""):
    """The daemon over the fake world alone, for a rule of the workflow or the prompt: the fake git says what a conflict and its resolution are."""
    scene.ctx = serve(scene.tmp, extra='base = "main"\n' + extra)
    scene.ctx.world.resolution = CONTENT


def in_git(scene):
    return hasattr(scene, "repository")


def move(scene):
    if not in_git(scene):
        scene.ctx.world.move_target()
    elif scene.local:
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


@given("task 1 is in a real git repository, which merges without the owner by its own push")
def _in_git_pushing(scene):
    real(scene, ALONE + 'merge_via = "push"\n')


@given("the remote refuses every push to the target")
def _refuses(scene):
    origin = scene.repository.origin
    git(origin, "worktree", "add", "-q", str(scene.tmp / "checked-out"), "main")     # git refuses a push to a branch that is checked out: `[remote rejected]`


@given("the target and task 1 change the same line")
def _conflicts(scene):
    if scene.ctx is None:       # no real git was asked for
        scripted(scene)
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


@given(parsers.re(r"the reviewer sends task 1 back (?P<count>\d+) times?"))
def _sent_back(scene, count):
    count = int(count)
    scene.ctx.engine.agent.verdicts[("reviewer", 1)] = [("no_go", {"findings": []})] * count + [("go", {})]


@given(parsers.parse("the target moves while the last of {count:d} reviews of task 1 runs"))
def _moves_during_the_last(scene, count):
    scene.ctx.engine.agent.effects[("reviewer", 1, count - 1)] = lambda world: move(scene)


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
    """How often the owner was asked for the merge of task 1: at the ask of the scheme, or at the merge itself."""
    return len([entry for entry in journal(scene.ctx).read() if str(entry.get("asked", "")).endswith(("owner yes on merge", "merge: approval"))])


@given("a file nobody committed is in the folder of task 1")
def _left_file(scene):
    (Path(scene.repository.adapter.worktree_of(branch(1))) / "left.txt").write_text("of nobody\n")


@given("the pull request of task 1 never shows a pushed head")
@given("the pull request of task 1 shows a pushed head a minute late")
def _late(scene):
    engine = scene.ctx.engine
    host, git_push = engine.host, engine.git.push

    def push(folder, expected):
        host.late[branch(1)] = host.branch_head(branch(1))
        return git_push(folder, expected)
    engine.git.push = push


@given("the code host shows no checks for a head just pushed")
def _not_yet(scene):
    scene.ctx.engine.host.appeared = False


@when("the target moves")
def _moves(scene):
    move(scene)


@when(parsers.parse("the checks of task {number:d} end green"))
def _green(scene, number):
    scene.ctx.world.checks_result = "passed"


@when("the checks of a new head of task 1 run on")
def _run_on(scene):
    scene.ctx.world.checks_result = "pending"


@when("the owner says yes to the merge of task 1")
def _yes(scene):
    [item] = [item for item in application.list_inbox(scene.ctx) if item["ref"] == reference(1)]
    application.answer_option(scene.ctx, item["qid"], "yes", None)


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


@when("somebody else pushes a commit to the branch of task 1")
def _pushed_by_hand(scene):
    other = scene.repository.other
    git(other, "fetch", "-q", "origin")
    git(other, "checkout", "-q", "-B", "by-hand", f"origin/{branch(1)}")
    commit(other, BY_HAND, "by hand\n")
    git(other, "push", "-q", "origin", f"HEAD:{branch(1)}")
    git(other, "checkout", "-q", "main")


@when("somebody else writes the branch of task 1 anew, without its commit")
def _written_anew(scene):
    other = scene.repository.other
    git(other, "fetch", "-q", "origin")
    git(other, "checkout", "-q", "-B", "anew", "origin/main")
    commit(other, "task-1-anew.txt", "anew\n")
    git(other, "push", "-q", "-f", "origin", f"HEAD:{branch(1)}")
    git(other, "checkout", "-q", "main")


def later(scene, minutes):
    now = scene.ctx.engine.now
    scene.ctx.engine.now = lambda: now() + timedelta(minutes=minutes)


@when("two minutes pass")
def _two_minutes(scene):
    later(scene, 2)


@when("a minute passes")
def _a_minute(scene):
    later(scene, 1)
    scene.ctx.engine.host.late.clear()


@then(parsers.re(r"the reviewer of task 2 was run (?P<count>\d+) times?"))
def _reviewer_of_two(scene, count):
    assert scene.ctx.engine.agent.runs("reviewer", 2) == int(count)


@then(parsers.re(r"the branch of task 1 was pushed (?P<count>\d+) times?"))
def _pushed(scene, count):
    assert scene.repository.pushes(branch(1)) == int(count)


def holds_target(scene, head):
    if not in_git(scene):
        return scene.ctx.world.target is not None and scene.ctx.world.holds_target(head)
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
    reviews = ("reviewer", "conflict review")      # a resolution of a conflict has its own review
    last = [entry for entry in journal(scene.ctx).read() if entry.get("step") in reviews and "result" in entry][-1]
    assert last["result"] == "go" and holds_target(scene, last["head"])


@then("the last review of task 1 read the commit of somebody else")
def _read_by_hand(scene):
    assert BY_HAND in scene.read[-1], scene.read


@then('the pull request of task 1 says "go" of its review')
def _body(scene):
    text = scene.ctx.world.bodies[branch(1)]
    assert text.partition("## Review\n")[2].startswith("go\n"), text


@then(parsers.parse("task {number:d} is merged into the target"))
def _merged(scene, number):
    [*_, last] = results(scene, "merge", number) or [{}]
    assert last.get("result") == "ok" and last["data"]["target"] == "main"
    assert scene.repository.holds(scene.repository.head("main"), last["head"])


@then("task 1 is not merged")
def _not_merged(scene):
    assert not [entry for entry in results(scene, "merge") if entry["result"] == "ok"]


@then(parsers.re(r"the owner was asked for the merge of task 1 (?P<count>\d+) times?"))
def _asked(scene, count):
    assert asked(scene) == int(count)


def about(scene, step):
    """The questions of task 1 about `step`, by name: `<step>` or `<step>: <result>`."""
    return [item["step"] for item in application.list_inbox(scene.ctx) if item["ref"] == reference(1) and item["step"].split(":")[0] == step]


@then("the inbox holds a question about the merge of task 1")
def _about_the_merge(scene):
    assert about(scene, "merge") == ["merge: refused"]


@then("the inbox holds a question about the pushed head of task 1")
def _about_the_push(scene):
    assert about(scene, "push") == ["push: not shown"]


@then("the inbox holds no question about the checks of task 1")
def _no_question(scene):
    assert about(scene, "checks") == []


@then("the inbox holds a question about the checks of task 1")
def _a_question(scene):
    assert about(scene, "checks") == ["checks: none"]


@then("task 1 goes on to its pull request once its checks appear and pass")
def _goes_on(scene):
    scene.ctx.engine.host.appeared = True
    step_until_it_waits(scene)
    assert branch(1) in scene.ctx.world.prs
