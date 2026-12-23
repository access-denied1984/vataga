"""Steps of `product/queue/lost-run.feature`: the work a lost run left, kept (or discarded) by the engine.

The world is the engine's fake world (`workflow_steps.serve`), whose worktree is a real git repository with a first commit. A run goes on until
the test ends it or says its process is gone, and the task is stepped in the test's own thread: no daemon thread, no agent process and no wait.
"""
import subprocess
from pathlib import Path

from pytest_bdd import given, parsers, then, when

from vataga.engine import application
from vataga.engine.agent import RUNNING
from vataga.engine.adapters.git import GitAdapter
from tests.product.steps import history_steps
from tests.product.steps.workflow_steps import REFERENCE, journal, serve, step_until_it_waits
from tests.product.world import Agent

FEATURE = "lost-run.feature"      # the steps it shares with other features call this module for a scenario of this file
KEEP = "wip: kept work of worker"
TAIL = "".join(f"line {n}\n" for n in range(1, 10))      # keeps the worker's line and the target's line apart, so their changes merge


class HeldAgent(Agent):
    """The fake agent whose run goes on until the test ends it (`ended`) or says its process is gone (`lost_handles`)."""

    def __init__(self, w):
        super().__init__(w)
        self.ended = set()

    def poll(self, handle):
        return RUNNING if handle in self.done and handle not in self.ended | self.lost_handles else super().poll(handle)

    def finish(self, handle):
        self.ended.add(handle)


def git(folder, *args):
    return subprocess.run(["git", "-C", str(folder), "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True, capture_output=True, text=True).stdout.strip()


def entries(scene):
    return journal(scene.ctx).read()


def agent_of(scene):
    return scene.ctx.engine.agent


def folder_of(scene):
    return next(e["folder"] for e in reversed(entries(scene)) if e.get("started") and e.get("folder"))


def head(scene):
    return git(folder_of(scene), "rev-parse", "HEAD")


def kept(scene):
    return [e for e in entries(scene) if "kept" in e]


def runs_of(scene, role):
    return [handle for found, _, handle in agent_of(scene).starts if found == role]


def running(scene):
    return [handle for _, _, handle in agent_of(scene).starts if agent_of(scene).poll(handle) == RUNNING]


def runs(scene, role):
    """Task 1 stepped until a run of `role` goes on; the runs before it end."""
    scene.ctx = serve(scene.tmp)
    scene.ctx.engine.agent = HeldAgent(scene.ctx.world)
    for _ in range(40):
        if runs_of(scene, role):
            return
        for handle in running(scene):
            agent_of(scene).finish(handle)
        application.step_task(scene.ctx, REFERENCE)
    raise AssertionError(f"no {role} was started: {entries(scene)[-10:]}")


def steps(scene):
    step_until_it_waits(scene)


def until_the_owner_is_asked(scene):
    """Task 1 stepped, and the runs it starts ended, until the owner's yes on its merge is all that is left."""
    for _ in range(20):
        steps(scene)
        if not running(scene):
            return
        for handle in running(scene):
            agent_of(scene).finish(handle)
    raise AssertionError(f"task 1 did not settle: {entries(scene)[-10:]}")


def track(scene, path):
    """The file `path` is in the first commit of the worktree; what the run does to it afterwards is a change of a tracked file."""
    folder = Path(folder_of(scene))
    (folder / path).write_text("one\n" + TAIL)
    git(folder, "add", path)
    git(folder, "commit", "-q", "-m", f"holds {path}")


def run_is_lost(scene, role, path=None, tracked=False):
    """The run of `role` left `path` changed (`tracked`: a file git has) and its process is gone."""
    scene.handle = runs_of(scene, role)[-1]
    if path is not None:
        if tracked:
            track(scene, path)
        (Path(folder_of(scene)) / path).write_text("two\n" + TAIL if tracked else "two\n")
    scene.head = head(scene)
    agent_of(scene).lost_handles.add(scene.handle)


@given(parsers.parse('the worker changed the tracked file "{path}" and its process is gone'))
def _worker_changed(scene, path):
    run_is_lost(scene, "worker", path, tracked=True)


@given(parsers.parse('the worker of task 1 was lost after it changed "{path}"'))
def _worker_was_lost(scene, path):
    runs(scene, "worker")
    run_is_lost(scene, "worker", path, tracked=True)


@given("the worker of task 1 was lost and its work was kept")
def _work_kept(scene):
    _worker_was_lost(scene, "a.py")
    application.step_task(scene.ctx, REFERENCE)
    assert kept(scene), entries(scene)


@given(parsers.parse('the worker wrote the new file "{path}", did not stage it, and its process is gone'))
def _worker_wrote(scene, path):
    run_is_lost(scene, "worker", path)


@given("the worker changed nothing and its process is gone")
def _worker_nothing(scene):
    run_is_lost(scene, "worker")


@given("task 1 is in review and its reviewer runs")
def _reviewer_runs(scene):
    runs(scene, "reviewer")


@given(parsers.parse('the reviewer changed "{path}" and its process is gone'))
def _reviewer_changed(scene, path):
    run_is_lost(scene, "reviewer", path, tracked=True)


@given("a commit in the worktree of task 1 fails")
def _commit_fails(scene):
    hook = Path(folder_of(scene)) / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)


@given("the target has moved")
def _target_moved(scene):
    folder = folder_of(scene)
    target = scene.tmp / "target"
    git(folder, "worktree", "add", "-b", "moving-target", str(target), scene.head)
    changed = target / "a.py"       # the file the lost run left changed: git refuses the merge until that change is committed
    changed.write_text(changed.read_text().replace("line 9", "target moved"))
    git(target, "add", "a.py")
    git(target, "commit", "-m", "move target")
    scene.target_commit = git(target, "rev-parse", "HEAD")
    real = GitAdapter(folder, "moving-target", scene.tmp, "origin", "sp-{number}")
    fake = scene.ctx.engine.git
    fake.base_ahead = lambda branch, base=None, *args: real.base_ahead(
        git(folder, "branch", "--show-current"), "moving-target", "local", False)
    fake.merge_base = lambda folder, base=None, *args: real.merge_base(folder, "moving-target", "local", False)


@when("the engine starts the worker of task 1 again")
def _starts_again(scene):
    # One wording in two features and one definition for it: two would leave which one runs to the order the modules load in.
    if scene.feature == "role-history.feature":
        history_steps.start(scene, "worker", ("done", {}))
    else:
        steps(scene)


# ---- the result

@then("the worktree of task 1 has no changes but the engine's own folder")
def _clean(scene):
    lines = git(folder_of(scene), "status", "--porcelain", "--untracked-files=all").splitlines()
    assert [line for line in lines if not line[3:].startswith(".vataga")] == []


@then(parsers.parse('the branch of task 1 has a commit "{message}" that holds the change of "{path}" and nothing of ".vataga/"'))
def _commit_holds(scene, message, path):
    folder = folder_of(scene)
    assert git(folder, "log", "-1", "--format=%s").startswith(message)
    assert git(folder, "show", "--name-only", "--format=", "HEAD").splitlines() == [path]
    assert git(folder, "show", f"HEAD:{path}") == ("two\n" + TAIL).strip()


@then("the journal of task 1 names that commit as the kept work of the worker")
def _journal_names(scene):
    [found] = kept(scene)
    assert found["kept"] == "worker" and found["handle"] == scene.handle and found["commit"] == head(scene), found


@then("the branch of task 1 has no new commit")
def _no_commit(scene):
    assert head(scene) == scene.head


@then(parsers.parse('the prompt of the next worker names "{path}" and the local ref that holds it'))
def _prompt_ref(scene, path):
    prompt = [p for role, _, p in agent_of(scene).prompts if role == "worker"][-1]
    assert path in prompt and f"refs/vataga/left/{scene.handle}" in prompt, prompt
    ref = f"refs/vataga/left/{scene.handle}"
    assert git(folder_of(scene), "show", f"{ref}:{path}") == "two", "the ref holds the file"


@then("the prompt of the worker names the commit of the kept work")
def _prompt_commit(scene):
    [found] = kept(scene)
    prompt = [p for role, _, p in agent_of(scene).prompts if role == "worker"][-1]
    assert found["commit"] in prompt, prompt


@then("the journal of task 1 names no kept work")
def _no_kept(scene):
    assert kept(scene) == []


@then("the reviewer of task 1 is started again")
def _reviewer_again(scene):
    assert len(runs_of(scene, "reviewer")) == 2 and agent_of(scene).poll(runs_of(scene, "reviewer")[-1]) == RUNNING, entries(scene)
    [found] = kept(scene)      # what the lost reviewer changed is discarded, and the journal says how many paths
    assert found["kept"] == "reviewer" and found["handle"] == scene.handle and found["discarded"] == 1, found


@then("the journal of task 1 names why the work could not be kept")
def _why(scene):
    [found] = kept(scene)
    assert found["kept"] == "worker" and found["failed"], found


@then("the worker of task 1 is started again on the worktree as it is")
def _again_as_it_is(scene):
    assert len(runs_of(scene, "worker")) == 2 and agent_of(scene).poll(runs_of(scene, "worker")[-1]) == RUNNING
    assert "a.py" in git(folder_of(scene), "status", "--porcelain")


@then("the base of task 1 is merged")
def _base_merged(scene):
    assert git(folder_of(scene), "merge-base", "--is-ancestor", scene.target_commit, "HEAD") == ""
    merged = git(folder_of(scene), "show", "HEAD:a.py").splitlines()
    assert merged[0] == "two" and merged[-1] == "target moved", merged
    found = [e for e in kept(scene) if e["handle"] == scene.handle]      # kept when the run was lost: a later run that found the change lying there is not it
    assert found, kept(scene)
    git(folder_of(scene), "merge-base", "--is-ancestor", found[0]["commit"], "HEAD")
