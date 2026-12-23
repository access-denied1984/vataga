"""Steps of `product/task-workflow/pushed-after-review.feature`: nothing of a task is on the remote before its review passed, and a stop keeps what
was not pushed. The real git is that of `target_taken_in_steps.py`; `scene` comes from conftest."""
from pytest_bdd import given, parsers, then, when

from vataga.engine import application
from tests.product.real_git import git
from tests.product.steps.stepwise_steps import body_of, committing, with_passing_reruns
from tests.product.steps.target_taken_in_steps import branch, real, results
from tests.product.steps.workflow_steps import REFERENCE, ctx_of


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
