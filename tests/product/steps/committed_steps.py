"""Steps of `product/task-workflow/done-committed.feature`: a worker that leaves files outside a commit. The worktree of the fake world is a real git
repository whose first commit holds `README.md`; the worker writes and commits there with git itself. `scene` comes from conftest."""
import subprocess
from pathlib import Path

from pytest_bdd import given, parsers, then, when

from vataga.engine import interpret, replay, settings
from vataga.engine.adapters.git import IDENTITY
from vataga.engine.decisions import Step
from vataga.engine.ports import Facts
from tests.product.steps.role_failed_steps import role_nodes, script, step_until
from tests.product.steps.untracked_steps import folder_of, write
from tests.product.steps.workflow_steps import BRANCH, REFERENCE, ctx_of, journal, reviews, settings_of
from tests.product.world import REPOSITORY

EDGE = "worker: not committed"
MARKER = "<<<<<<<"


def git(folder, *args, check=True):
    return subprocess.run(["git", "-C", str(folder), *IDENTITY, *args], check=check, capture_output=True, text=True).stdout.strip()


def commit_all(folder):
    git(folder, "add", "-A")
    git(folder, "commit", "-q", "--allow-empty", "-m", "the worker's own commit")


def leave(folder, how, path):
    if how == "edits":
        (Path(folder) / path).write_text("edited\n")
    elif how == "deletes":
        (Path(folder) / path).unlink()
    else:
        assert how in ("writes", "stages"), how
        (Path(folder) / path).write_text("new\n")
        if how == "stages":
            git(folder, "add", path)


def acts(scene, role, act):
    ctx_of(scene).engine.agent.acts.setdefault((role, 1), []).append(act)


def leaves_then_commits(scene, how, path, first):
    """Run `first` (0 the first) of the worker leaves the file, the next one commits everything there is."""
    acts(scene, "worker", lambda folder, run: leave(folder, how, path) if run == first else commit_all(folder) if run == first + 1 else None)


def watch_reviews(scene):
    """What each review of task 1 finds at the head of the worktree: `scene.reviewed` [(commit, its files)]."""
    if not hasattr(scene, "reviewed"):
        scene.reviewed = []
        acts(scene, "reviewer", lambda folder, run: scene.reviewed.append((git(folder, "rev-parse", "HEAD"), git(folder, "ls-tree", "-r", "--name-only", "HEAD").splitlines())))


@given(parsers.re(r'the worker of task 1 (?P<how>edits|deletes|writes|stages) the file "(?P<path>[^"]+)" in its first run and commits it in its second'))
def _first_then_commits(scene, how, path):
    leaves_then_commits(scene, how, path, 0)


@given(parsers.parse('the worker of task 1 writes the file "{path}" in its second run and commits it in its third'))
def _second_then_commits(scene, path):
    leaves_then_commits(scene, "writes", path, 1)
    watch_reviews(scene)


@given(parsers.parse('the worker of task 1 writes the file "{path}" in every run and never commits it'))
def _never_commits(scene, path):
    acts(scene, "worker", write(path))
    watch_reviews(scene)


@given(parsers.parse('the worker of task 1 writes the file "{path}" in every run and no commit can be made in its worktree'))
def _cannot_commit(scene, path):
    def refuse(folder, run):
        hook = Path(folder) / ".git" / "hooks" / "pre-commit"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
    acts(scene, "worker", refuse)
    acts(scene, "worker", write(path))


@given("the worker of task 1 changes nothing")
def _changes_nothing(scene):
    ctx_of(scene)


@given("the worker of task 1 writes only a file the repository ignores")
def _only_ignored(scene):
    ctx_of(scene).world.ignored.append(".venv")
    acts(scene, "worker", write(".venv/bin/python"))


@given(parsers.parse('the reviewer of task 1 says "{first}" in its first run and "{second}" in its second'))
def _reviewer_says(scene, first, second):
    script(scene, "reviewer", (first, {"findings": []}), (second, {}))


@given("the target of task 1 moves while the first run of its worker goes on")
def _target_moves(scene):
    ctx_of(scene).engine.agent.effects[("worker", 1, 0)] = lambda world: world.ahead.__setitem__((BRANCH, "main"), 1)


@given("the workflow of task 1 has no edge for the result not committed")
def _no_edge(scene):
    ctx = ctx_of(scene)
    if any(edge.id == EDGE for edge in ctx.loaded.scheme(REPOSITORY, "task").edges):
        settings_of(ctx, f'[workflows.task.edges."{EDGE}"]\ndisabled = true\n')


# ---- a conflict in the worktree: made by git itself, once, by the first merge of the target

def unmerged(folder):
    return Path(folder).is_dir() and bool(git(folder, "diff", "--name-only", "--diff-filter=U"))


@given("the merge of the target into task 1 conflicts")
def _conflicts(scene):
    port = ctx_of(scene).engine.git
    merged, scene.conflicted = port.merge_base, False

    def merge_base(folder, base=None, *more):
        if not scene.conflicted:
            scene.conflicted = True
            own = git(folder, "rev-parse", "HEAD")
            (Path(folder) / "README.md").write_text("of the target\n")
            git(folder, "commit", "-qam", "of the target")
            target = git(folder, "rev-parse", "HEAD")
            git(folder, "reset", "-q", "--hard", own)
            (Path(folder) / "README.md").write_text("of the task\n")
            git(folder, "commit", "-qam", "of the task")
            git(folder, "merge", target, check=False)
        if unmerged(folder):
            return "conflict"
        git(folder, "merge", "--no-edit", "HEAD")        # refused, as by the real port, while a merge is not concluded
        return merged(folder, base, *more)
    port.merge_base = merge_base
    port.conflict = lambda branch: unmerged(folder_of(scene))


def resolve(folder):
    (Path(folder) / "README.md").write_text("of both\n")
    git(folder, "add", "README.md")


@given("the worker of task 1 resolves the conflict and does not commit the merge")
def _resolves(scene):
    acts(scene, "worker", lambda folder, run: resolve(folder) if unmerged(folder) else None)


@given("the worker of task 1 leaves the conflict in its first run for it and resolves and commits it in its second")
def _leaves_conflict(scene):
    seen = []

    def act(folder, run):
        if unmerged(folder):
            seen.append(run)
            if len(seen) == 2:
                resolve(folder)
                commit_all(folder)
    acts(scene, "worker", act)


# ---- what came of it

def entries(scene):
    return journal(scene.ctx).read()


def worker_starts(scene):
    return [i for i, entry in enumerate(entries(scene)) if entry.get("started") == "worker" and entry.get("handle")]


@then(parsers.parse('the second prompt of the worker of task 1 names the file "{path}"'))
def _prompt_names(scene, path):
    prompts = [prompt for role, subject, prompt in scene.ctx.engine.agent.prompts if (role, subject) == ("worker", 1)]
    assert path not in prompts[0] and path in prompts[1]


@then(parsers.parse('the second review of task 1 read a head that holds "{path}"'))
def _second_review(scene, path):
    assert path in scene.reviewed[1][1], scene.reviewed


@then(parsers.parse('the only review of task 1 read a head that holds "{path}"'))
def _only_review(scene, path):
    assert len(scene.reviewed) == len(reviews(scene)) == 1 and path in scene.reviewed[0][1], scene.reviewed


@then("the prompt of that review names the commit the engine made")
def _review_told(scene):
    [prompt] = [prompt for role, subject, prompt in scene.ctx.engine.agent.prompts if (role, subject) == ("reviewer", 1)]
    [kept] = [entry for entry in entries(scene) if entry.get("kept") == "worker"]
    assert kept["commit"] == scene.reviewed[0][0] and kept["commit"] in prompt


@then("the target was merged into task 1 only after the second run of its worker")
def _merged_after(scene):
    starts = worker_starts(scene)
    assert len(starts) == 2, f"the worker was run {len(starts)} times"
    merges = [i for i, entry in enumerate(entries(scene)) if entry.get("started") == "merge base" and i > starts[0]]
    assert merges and min(merges) > starts[1]


@then("every role node that writes code is run again on the result not committed, also when the target has moved")
def _shipped_again(scene):
    live = settings.SettingsLive(scene.loaded, None)
    found = [(workflow, scheme, node.id) for workflow, scheme, node in role_nodes(scene) if live.writes_code(replay.role_of(node, live))]
    assert {workflow for workflow, _, _ in found} == {"task", "task local", "pr comments"}
    scene.decided = {}
    for workflow, scheme, node in found:
        walked = [{"step": "merge base", "result": "ok", "source": "engine"},
                  {"step": node, "result": "not committed", "source": "role", "role": scheme.nodes[node].role, "per": {"threads": ""}}]     # no new comment since
        for ahead in (0, 1):
            facts = Facts(task=None, head="h", base="main", pr=1, checks="passed", closed=False, base_ahead=ahead)
            [decision] = interpret.decide(scheme, facts, walked, live)
            assert isinstance(decision, Step) and decision.name == node, (workflow, ahead, decision)
            scene.decided[workflow, ahead] = decision


@then("that run spends no round")
def _shipped_uncounted(scene):
    assert all(decision.uncounted for decision in scene.decided.values()), scene.decided


@then("the branch of task 1 holds the merge")
def _holds_merge(scene):
    assert git(folder_of(scene), "rev-list", "--merges", "--count", "HEAD") == "1"
    assert git(folder_of(scene), "status", "--porcelain") == ""


@then("no commit of task 1 holds a conflict marker")
def _no_marker(scene):
    folder = folder_of(scene)
    held = [commit for commit in git(folder, "rev-list", "HEAD").splitlines() if MARKER in git(folder, "show", f"{commit}:README.md")]
    assert scene.conflicted and not unmerged(folder) and held == []


@then(parsers.parse('the worktree of task 1 still holds the file "{path}"'))
def _still_there(scene, path):
    assert (folder_of(scene) / path).is_file()


# ---- a file that appears after the review (`role-failed.feature`)

@when("the engine steps task 1 until its review is recorded")
def _until_reviewed(scene):
    ctx_of(scene)
    step_until(scene, REFERENCE, lambda: bool(reviews(scene)))


@when(parsers.parse('a process the worker left running writes the untracked file "{path}"'))
def _late_write(scene, path):
    write(path)(folder_of(scene), 0)
