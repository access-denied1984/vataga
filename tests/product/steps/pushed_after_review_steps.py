"""Steps of `product/task-workflow/pushed-after-review.feature`: nothing of a task is on the remote before its review passed, and a stop keeps what
was not pushed. The real git is that of `target_taken_in_steps.py`; `scene` comes from conftest."""
from pytest_bdd import given, parsers, then, when

from vataga.engine import application
from tests.product.real_git import SHARED, commit, git
from tests.product.steps.stepwise_steps import body_of, committing, with_passing_reruns
from tests.product.steps.target_taken_in_steps import _yes, branch, move, real, results
from tests.product.steps.workflow_steps import REFERENCE, ctx_of, step_until_it_waits


def step_until(scene, done):
    for _ in range(80):
        if done():
            return
        application.step_task(scene.ctx, REFERENCE)
    raise AssertionError("task 1 did not get there in 80 steps")


@when("the reviewer of task 1 runs")
def _reviewer_runs(scene):
    scene.seen = []
    scene.ctx.engine.agent.effects[("reviewer", 1, 0)] = lambda world: scene.seen.append(scene.repository.head(branch(1)))
    step_until(scene, lambda: scene.seen)


@then("the remote has no branch of task 1")
def _no_branch(scene):
    assert scene.seen == [None]


@given(parsers.parse("task 1 carries a plan of {count:d} steps"))
def _carries(scene, count):
    ctx_of(scene).world.task_bodies[1] = body_of(count)
    committing(scene)
    with_passing_reruns(scene)


@when("the engine steps task 1 until its first push")
def _until_push(scene):
    step_until(scene, lambda: scene.ctx.world.pushes)


@given("the worker of task 1 has committed and nothing was pushed")
def _committed(scene):
    real(scene)
    step_until(scene, lambda: results(scene, "worker"))
    scene.committed = scene.repository.adapter.commit(branch(1))
    assert scene.repository.head(branch(1)) is None


@when("the owner stops task 1 and starts it again on its old branch")
def _stops_and_keeps(scene):
    application.stop_task(scene.ctx, REFERENCE)
    step_until(scene, lambda: results(scene, "cleanup"))
    assert scene.repository.adapter.worktree_of(branch(1)) is None, "the worktree of a stopped round goes"
    scene.found = []
    scene.ctx.engine.agent.acts[("worker", 1)].insert(0, lambda folder, run: scene.found.append(git(folder, "log", "--format=%H")))
    application.restart_task(scene.ctx, REFERENCE, keep_branch=True)
    step_until(scene, lambda: scene.found)


@then("the worker of task 1 finds its commit")
def _finds(scene):
    assert scene.committed in scene.found[0].split()


# ---- after a conflict only its resolution is reviewed

NOT_REVIEWED = '[repositories.demo.workflows."task".edges."resolution gate: review"]\nwhen = "false"\n'
OF_A_RESOLUTION = "the resolution of a merge conflict"


def reviews_told(scene):
    return [prompt for role, number, prompt in scene.ctx.engine.agent.prompts if (role, number) == ("reviewer", 1)]


def runs(scene, role):
    return scene.ctx.engine.agent.runs(role, 1)


def conflicting(scene, extra=""):
    """The world where the target moves over the line of task 1 while its first review runs."""
    if getattr(scene, "ctx", None) is None:
        real(scene, extra)
    scene.conflicts = True
    scene.ctx.engine.agent.effects[("reviewer", 1, 0)] = lambda world: move(scene)


def resolved(scene):
    step_until(scene, lambda: len(results(scene, "worker")) == 2)


@given("the worker of task 1 resolved a conflict and dropped the line of the target")
def _dropped(scene):
    conflicting(scene)
    work = scene.ctx.engine.agent.acts[("worker", 1)][0]

    def drop(folder, run):
        if git(folder, "diff", "--name-only", "--diff-filter=U"):
            commit(folder, SHARED, "run 0 of task 1\n")
        else:
            work(folder, run)
    scene.ctx.engine.agent.acts[("worker", 1)] = [drop]
    resolved(scene)


@when(parsers.parse('the reviewer says "{verdict}" to the resolution'))
def _says(scene, verdict):
    agent = scene.ctx.engine.agent
    agent.verdicts[("reviewer", 1)] = [("go", {}), (verdict, {"findings": []}), ("go", {})]
    scene.pushed_then = []
    agent.effects[("worker", 1, 2)] = lambda world: scene.pushed_then.append(scene.repository.head(branch(1)))
    step_until(scene, lambda: scene.pushed_then)


@then("the worker of task 1 is run again")
def _again(scene):
    assert runs(scene, "worker") == 3


@then("the task itself is not reviewed again")
def _not_the_task(scene):
    step_until(scene, lambda: scene.repository.head(branch(1)))
    told = reviews_told(scene)
    assert len(told) == 3 and [OF_A_RESOLUTION in prompt for prompt in told] == [False, True, True]


@then("nothing was pushed")
def _nothing(scene):
    assert scene.pushed_then == [None]


@then("the last review of task 1 was given only what the worker made of the conflict")
def _only_the_resolution(scene):
    last = reviews_told(scene)[-1]
    assert runs(scene, "reviewer") == 2 and OF_A_RESOLUTION in last
    assert "-<<<<<<< " in last and "+of both" in last and "CONFLICT (content)" in last
    assert "git diff origin/main...HEAD" not in last


@given("the target deleted a file that task 1 changed, and the worker kept it")
def _deleted(scene):
    conflicting(scene)

    def delete(world):
        other = scene.repository.other
        git(other, "pull", "-q", "origin", "main")
        git(other, "rm", "-q", SHARED)
        git(other, "commit", "-q", "-m", "delete")
        git(other, "push", "-q", "origin", "main")
    scene.ctx.engine.agent.effects[("reviewer", 1, 0)] = delete


@when("the resolution is reviewed")
def _is_reviewed(scene):
    step_until(scene, lambda: runs(scene, "reviewer") == 2)


@then("the reviewer is told that the target deleted that file")
def _told(scene):
    last, target = reviews_told(scene)[-1], scene.repository.head("main")
    assert f"CONFLICT (modify/delete): {SHARED} deleted in {target}" in last
    assert f"the target is {target}" in last


@given("the settings of the repository switch the review of a resolution off")
def _off(scene):
    real(scene, NOT_REVIEWED)


@given("the worker of task 1 resolved a conflict")
def _resolved(scene):
    conflicting(scene)
    resolved(scene)


@given("the worker of task 1 resolved a conflict and the checks failed after the push")
def _checks_failed(scene):
    conflicting(scene)
    scene.ctx.world.checks_result = "failed"
    step_until(scene, lambda: results(scene, "checks"))
    assert results(scene, "checks")[-1]["result"] == "failed" and runs(scene, "reviewer") == 1


@when("the worker of task 1 commits a fix")
def _fixes(scene):
    scene.ctx.world.checks_result = "passed"
    scene.at_review = []
    scene.ctx.engine.agent.effects[("reviewer", 1, 1)] = lambda world: scene.at_review.append(scene.repository.head(branch(1)))
    scene.before = scene.repository.head(branch(1))
    step_until(scene, lambda: scene.repository.head(branch(1)) != scene.before)


@then("the reviewer of task 1 reads that fix before the next push")
def _reads_the_fix(scene):
    assert scene.at_review == [scene.before], "the fix was pushed before its review"
    assert OF_A_RESOLUTION not in reviews_told(scene)[-1]


@given("the owner said yes to the merge of task 1")
def _said_yes(scene):
    real(scene)
    scene.conflicts = True
    step_until_it_waits(scene)
    _yes(scene)


@given("the worker of task 1 resolved a conflict since")
def _since(scene):
    move(scene)
    resolved(scene)
