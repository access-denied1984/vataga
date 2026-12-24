"""Steps of `product/task-workflow/pushed-by-somebody-else.feature`: somebody else writes to the branch of a task on `origin` while its worker runs. The
world is the real git of `target_taken_in_steps.py`; `scene` comes from conftest."""
from pytest_bdd import given, parsers, then, when

from vataga.engine import application
from tests.product.real_git import commit, git
from tests.product.steps.target_taken_in_steps import BY_HAND, about, branch, reference


def during(scene, run, change):
    """`change(other)` on the clone of somebody else, on the branch of the task, as run `run` of the worker starts; the head it pushes is `scene.theirs`."""
    def act(world):
        other = scene.repository.other
        git(other, "fetch", "-q", "origin")
        git(other, "checkout", "-q", "-B", "by-hand", f"origin/{branch(1)}")
        change(other)
        git(other, "push", "-q", "-f", "origin", f"HEAD:{branch(1)}")
        scene.theirs = git(other, "rev-parse", "HEAD")
        git(other, "checkout", "-q", "main")
    scene.ctx.engine.agent.effects[("worker", 1, run - 1)] = act


@given(parsers.parse("somebody else pushes a commit to the branch of task 1 during run {run:d} of its worker"))
def _pushes(scene, run):
    during(scene, run, lambda other: commit(other, BY_HAND, "by hand\n"))


@given(parsers.parse("somebody else pushes a change of the same line to the branch of task 1 during run {run:d} of its worker"))
def _pushes_the_same_line(scene, run):
    during(scene, run, lambda other: commit(other, "task-1.txt", "by hand\n"))


@given(parsers.parse("somebody else writes the branch of task 1 anew during run {run:d} of its worker"))
def _writes_anew(scene, run):
    def anew(other):
        git(other, "reset", "-q", "--hard", "origin/main")
        commit(other, BY_HAND, "by hand\n")
    during(scene, run, anew)


@given(parsers.parse("somebody else deletes the branch of task 1 during run {run:d} of its worker"))
def _deletes(scene, run):
    scene.ctx.engine.agent.effects[("worker", 1, run - 1)] = lambda world: git(scene.repository.other, "push", "-q", "origin", f":{branch(1)}")


@given(parsers.parse("the worker of task 1 writes its branch anew in run {run:d}"))
def _worker_writes_anew(scene, run):
    def anew(folder, now):
        if now == run - 1:
            git(folder, "reset", "-q", "--hard", "origin/main")
            commit(folder, "task-1-anew.txt", "anew\n")
    scene.ctx.engine.agent.acts[("worker", 1)].append(anew)


@given(parsers.re(r"the checks of task 1 fail (?P<count>\d+) times?"))
def _checks_fail_first(scene, count):
    """Red until the worker has run once more for each failure: its branch is on the remote by then."""
    def mend(folder, now):
        scene.ctx.world.checks_result = "passed" if now >= int(count) else "failed"
    scene.ctx.engine.agent.acts[("worker", 1)].append(mend)


@when("the owner puts the folder of task 1 on the remote branch")
def _follows(scene):
    folder = scene.repository.adapter.worktree_of(branch(1))
    git(folder, "fetch", "-q", "origin")
    git(folder, "reset", "-q", "--hard", f"origin/{branch(1)}")


@when('the owner says "retry" to the question about the push of task 1')
def _retries(scene):
    asked = next(item for item in application.list_inbox(scene.ctx) if item["ref"] == reference(1) and item["step"].startswith("push: "))
    application.answer_option(scene.ctx, asked["qid"], "retry", None)


@given("the worker of task 1 never finishes a merge")
def _unable(scene):
    scene.unable = True


@then("the target holds the commit of somebody else and the last commit of the worker")
def _holds_both(scene):
    target = scene.repository.head("main")
    assert scene.repository.holds(target, scene.theirs), "the commit of somebody else is lost"
    assert git(scene.repository.origin, "show", f"{target}:task-1.txt") == "run 1 of task 1", "the last commit of the worker is lost"


@then("the worker of task 1 was told that somebody else pushed to its branch")
def _told(scene):
    prompts = [text for role, subject, text in scene.ctx.engine.agent.prompts if (role, subject) == ("worker", 1)]
    assert "somebody else pushed" in prompts[-1] and "somebody else pushed" not in prompts[0]


@then("the inbox holds a question about the conflict of task 1")
def _asked(scene):
    assert [item["step"] for item in application.list_inbox(scene.ctx) if item["ref"] == reference(1)]


@then("the inbox holds a question about the push of task 1")
def _asked_about_the_push(scene):
    assert about(scene, "push") in (["push: rewritten"], ["push: dropped"])


@then("the branch of task 1 still ends with the commit of somebody else")
def _kept(scene):
    assert scene.repository.head(branch(1)) == scene.theirs
