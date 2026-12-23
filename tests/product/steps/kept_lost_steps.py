"""Steps of `product/queue/lost-run.feature`: the work a lost run left, kept (or discarded) by the engine.

The world is the update world: a daemon over the fake repositories whose worktree is a real git repository with a first commit. A lost run is a
real one the test kills (`lost_steps.lose`), so what the engine reads is what a lost process leaves.
"""
import subprocess
from pathlib import Path

from pytest_bdd import given, parsers, then, when

from vataga.engine.agent import RUNNING
from tests.product.steps.lost_steps import entries, lose, steps_until_it_waits
from tests.product.steps.update_steps import drive, world_of, worker_runs

KEEP = "wip: kept work of worker"


def git(folder, *args):
    return subprocess.run(["git", "-C", str(folder), "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True, capture_output=True, text=True).stdout.strip()


def folder_of(world):
    return next(e["folder"] for e in reversed(entries(world)) if e.get("started") and e.get("folder"))


def head(scene):
    return git(folder_of(scene.update), "rev-parse", "HEAD")


def kept(world):
    return [e for e in entries(world) if "kept" in e]


def runs_of(world, role):
    return [handle for found, _, handle in world.agent.starts if found == role]


def track(scene, path):
    """The file `path` is in the first commit of the worktree; what the run does to it afterwards is a change of a tracked file."""
    folder = Path(folder_of(scene.update))
    (folder / path).write_text("one\n")
    git(folder, "add", path)
    git(folder, "commit", "-q", "-m", f"holds {path}")
    scene.head = head(scene)


def run_is_lost(scene, role, edit):
    world = scene.update
    scene.handle = runs_of(world, role)[-1]
    if edit is not None:
        if edit == "tracked":
            track(scene, "a.py")
        (Path(folder_of(world)) / ("a.py" if edit == "tracked" else "new.py")).write_text("two\n")
    scene.head = head(scene)
    lose(world, scene.handle)


@given(parsers.parse('the worker changed the tracked file "{path}" and its process is gone'))
@given(parsers.parse('the worker of task 1 was lost after it changed "{path}"'))
@given(parsers.parse('the worker of task 1 was lost and its work was kept'))
def _worker_changed(scene, path="a.py"):
    if getattr(scene, "update", None) is None:
        _runs(scene)
    run_is_lost(scene, "worker", "tracked")


@given(parsers.parse('the worker wrote the new file "{path}", did not stage it, and its process is gone'))
def _worker_wrote(scene, path):
    run_is_lost(scene, "worker", "new")


@given("the worker changed nothing and its process is gone")
def _worker_nothing(scene):
    run_is_lost(scene, "worker", None)


def _runs(scene):
    world = world_of(scene, ("alpha",))
    drive(world, lambda: worker_runs(world, "alpha", 1) and not world.in_flight("alpha#1"), "task 1's worker to run with its step harvested")


@given("task 1 is in review and its reviewer runs")
def _reviewer_runs(scene):
    world = world_of(scene, ("alpha",))

    def reviewing():
        for handle in [h for role, _, h in world.agent.starts if role == "worker" and world.agent.poll(h) == RUNNING]:
            world.agent.finish(handle)
        reviewer = [h for role, _, h in world.agent.starts if role == "reviewer"]
        return bool(reviewer) and world.agent.poll(reviewer[-1]) == RUNNING and not world.in_flight("alpha#1")
    drive(world, reviewing, "task 1's reviewer to run")


@given(parsers.parse('the reviewer changed "{path}" and its process is gone'))
def _reviewer_changed(scene, path):
    run_is_lost(scene, "reviewer", "tracked")


@given("a commit in the worktree of task 1 fails")
def _commit_fails(scene):
    hook = Path(folder_of(scene.update)) / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)


@given("the target has moved")
def _target_moved(scene):
    world = scene.update.world
    branch, base = next(iter(world.worktrees.values())), world.prepared[-1][1]
    world.ahead[(branch, base)] = 1


@when("the engine starts the worker of task 1 again")
def _starts_again(scene):
    steps_until_it_waits(scene.update)


def until_the_owner_is_asked(scene):
    """The daemon steps task 1 and ends the runs it starts, until the owner's yes on its merge is all that is left."""
    world = scene.update
    for _ in range(20):
        steps_until_it_waits(world)
        running = [h for _, _, h in world.agent.starts if world.agent.poll(h) == RUNNING]
        if not running:
            return
        for handle in running:
            world.agent.finish(handle)
    raise AssertionError(f"task 1 did not settle: {entries(world)[-10:]}")


# ---- the result

@then("the worktree of task 1 has no changes but the engine's own folder")
def _clean(scene):
    lines = git(folder_of(scene.update), "status", "--porcelain", "--untracked-files=all").splitlines()
    assert [line for line in lines if not line[3:].startswith(".vataga")] == []


@then(parsers.parse('the branch of task 1 has a commit "{message}" that holds the change of "{path}" and nothing of ".vataga/"'))
def _commit_holds(scene, message, path):
    folder = folder_of(scene.update)
    assert git(folder, "log", "-1", "--format=%s").startswith(message)
    assert git(folder, "show", "--name-only", "--format=", "HEAD").splitlines() == [path]


@then("the journal of task 1 names that commit as the kept work of the worker")
def _journal_names(scene):
    [found] = kept(scene.update)
    assert found["kept"] == "worker" and found["handle"] == scene.handle and found["commit"] == head(scene), found


@then("the branch of task 1 has no new commit")
def _no_commit(scene):
    assert head(scene) == scene.head


@then(parsers.parse('the prompt of the next worker names "{path}" and the local ref that holds it'))
def _prompt_ref(scene, path):
    prompt = [p for role, _, p in scene.update.agent.prompts if role == "worker"][-1]
    assert path in prompt and f"refs/vataga/left/{scene.handle}" in prompt, prompt
    ref = f"refs/vataga/left/{scene.handle}"
    assert git(folder_of(scene.update), "show", f"{ref}:{path}") == "two", "the ref holds the file"


@then("the prompt of the worker names the commit of the kept work")
def _prompt_commit(scene):
    [found] = kept(scene.update)
    prompt = [p for role, _, p in scene.update.agent.prompts if role == "worker"][-1]
    assert found["commit"] in prompt, prompt


@then("the journal of task 1 names no kept work")
def _no_kept(scene):
    assert kept(scene.update) == []


@then("the reviewer of task 1 is started again")
def _reviewer_again(scene):
    world = scene.update
    assert len(runs_of(world, "reviewer")) == 2 and world.agent.poll(runs_of(world, "reviewer")[-1]) == RUNNING, entries(world)
    [found] = kept(world)      # what the lost reviewer changed is discarded, and the journal says how many paths
    assert found["kept"] == "reviewer" and found["handle"] == scene.handle and found["discarded"] >= 1, found


@then("the journal of task 1 names why the work could not be kept")
def _why(scene):
    [found] = kept(scene.update)
    assert found["kept"] == "worker" and found["failed"], found


@then("the worker of task 1 is started again on the worktree as it is")
def _again_as_it_is(scene):
    world = scene.update
    assert len(runs_of(world, "worker")) == 2 and world.agent.poll(runs_of(world, "worker")[-1]) == RUNNING
    assert "a.py" in git(folder_of(world), "status", "--porcelain")


@then("the base of task 1 is merged")
def _base_merged(scene):
    assert scene.update.world.merged_bases, entries(scene.update)
