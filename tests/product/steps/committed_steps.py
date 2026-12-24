"""Steps of `product/task-workflow/done-committed.feature`: a worker that leaves files outside a commit. The worktree of the fake world is a real git
repository whose first commit holds `README.md`; the worker writes and commits there with git itself. `scene` comes from conftest."""
import subprocess
from pathlib import Path

from pytest_bdd import given, parsers, then, when

from vataga.engine import interpret, replay, settings
from vataga.engine.adapters.git import IDENTITY, GitAdapter
from vataga.engine.decisions import Step
from vataga.engine.ports import Facts
from tests.product.steps.role_failed_steps import ANSWERED, OTHER_WAY, role_nodes, script, step_until
from tests.product.steps.untracked_steps import folder_of, write
from tests.product.steps.workflow_steps import BRANCH, REFERENCE, ctx_of, journal, reviews, settings_of
from tests.product.world import REPOSITORY

EDGE = "worker: not committed"
MARKER = "<<<<<<<"
MARKED = "<<<<<<< ours\nmine\n=======\ntheirs\n>>>>>>> theirs\n"
REFS = "refs/vataga"
ASKED = {"question": "Which way?", "options": [{"id": "this-way", "label": "This way"}, {"id": "other-way", "label": "The other way"}]}
ENDS = {"done": ("done", {}), "failed": ("failed", {"reason": "the client ended"}), "ask_owner": ("ask_owner", ASKED)}


def git(folder, *args, check=True):
    return subprocess.run(["git", "-C", str(folder), *IDENTITY, *args], check=check, capture_output=True, text=True).stdout.strip()


def commit_all(folder):
    git(folder, "add", "-A")
    git(folder, "commit", "-q", "--allow-empty", "-m", "the worker's own commit")


def leave(folder, how, path):
    if how == "edits":
        (Path(folder) / path).write_text("edited\n")
    elif how == "deletes":
        (Path(folder) / path).unlink(missing_ok=True)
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


@given(parsers.parse('the worker of task 1 edits the file "{path}" in its first run, ends it with "{result}" and commits the file in its second'))
def _ends_then_commits(scene, path, result):
    if result == "ask_owner":
        settings_of(ctx_of(scene), ANSWERED)
        script(scene, "orchestrator", ("answer", OTHER_WAY))
    script(scene, "worker", ENDS[result], ("done", {}))
    leaves_then_commits(scene, "edits", path, 0)


@given(parsers.parse('the worker of task 1 writes the file "{path}" in its second run and commits it in its third'))
def _second_then_commits(scene, path):
    leaves_then_commits(scene, "writes", path, 1)
    watch_reviews(scene)


@given(parsers.re(r'the worker of task 1 (?P<how>edits|deletes|stages) the file "(?P<path>[^"]+)" in every run and never commits it'))
def _never_commits(scene, how, path):
    acts(scene, "worker", lambda folder, run: leave(folder, how, path))
    watch_reviews(scene)


@given(parsers.parse('the worker of task 1 commits its work and writes the new file "{path}" in every run'))
def _commits_and_writes(scene, path):
    def act(folder, run):
        leave(folder, "stages", "work.py")
        git(folder, "commit", "-q", "--allow-empty", "-m", "the worker's own commit")
        leave(folder, "writes", path)
    acts(scene, "worker", act)
    watch_reviews(scene)


@given(parsers.parse('the worker of task 1 writes the new file "{path}" in its first two runs and commits it from the local ref in its third'))
def _takes_back(scene, path):
    def act(folder, run):
        if run < 2:
            leave(folder, "writes", path)
        elif run == 2:
            git(folder, "checkout", kept_ref(folder), "--", path)
            git(folder, "commit", "-q", "-m", "the worker's own commit")
    acts(scene, "worker", act)
    watch_reviews(scene)


@given('the worker of task 1 edits the file "README.md" in every run and no commit can be made in its folder')
def _cannot_commit(scene):
    def refuse(folder, run):
        hook = Path(folder) / ".git" / "hooks" / "pre-commit"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
        leave(folder, "edits", "README.md")
    acts(scene, "worker", refuse)


@given('the worker of task 1 edits the file "README.md" in every run and leaves a conflict marker in it')
def _leaves_marker(scene):
    def act(folder, run):
        (Path(folder) / "README.md").write_text(MARKED)
        git(folder, "add", "README.md")
    acts(scene, "worker", act)


@given("the worker of task 1 changes nothing")
def _changes_nothing(scene):
    ctx_of(scene)


@given("the worker of task 1 writes only a file the repository ignores")
def _only_ignored(scene):
    ctx_of(scene).world.ignored.append(".venv")
    acts(scene, "worker", write(".venv/bin/python"))


@given("the worker of task 1 leaves a process running in every run")
def _leaves_process(scene):
    """The process lives until the agent port is told to stop its run: signalled first, gone at the next call. Every look of the engine at the worktree
    until the review notes whether it still lived."""
    engine = ctx_of(scene).engine
    alive, scene.looks = set(), []
    acts(scene, "worker", lambda folder, run: alive.add(engine.agent.starts[-1][2]))
    looks = engine.git.status_outside

    def stop(handle, force=False):
        if handle not in alive:
            return "gone"
        alive.discard(handle)
        return "signalled"

    def status_outside(folder, keep):
        if engine.agent.runs("worker", 1) and not engine.agent.runs("reviewer", 1):
            scene.looks.append(bool(alive))
        return looks(folder, keep)
    engine.agent.stop, engine.git.status_outside, scene.alive = stop, status_outside, alive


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
        # No edge names the result; the required default takes it. The engine commits
        # at once, and the example checks that the worker runs once.
        settings_of(ctx, f'[workflows.task.edges."{EDGE}"]\ndisabled = true\n[workflows.task.edges."worker: else"]\nfrom = "worker"\nto = "@owner"\n')


# ---- a conflict in the worktree: made by git itself, once, by the first merge of the target

def open_merge(folder):
    """Whether the real port calls the worktree a conflict."""
    return Path(folder).is_dir() and GitAdapter(folder, None, folder, "origin", "sp-{number}").conflict(git(folder, "branch", "--show-current"))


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
        if open_merge(folder):
            return "conflict"
        git(folder, "merge", "--no-edit", "HEAD")        # refused, as by the real port, while a merge is not concluded
        return merged(folder, base, *more)
    port.merge_base = merge_base
    port.conflict = lambda branch: open_merge(folder_of(scene))


def merging(folder):
    return bool(git(folder, "rev-parse", "-q", "--verify", "MERGE_HEAD", check=False))


def resolve(folder, text="of both\n"):
    (Path(folder) / "README.md").write_text(text)
    git(folder, "add", "README.md")


@given(parsers.re(r"the worker of task 1 resolves the conflict with the text of (?P<whose>both|task 1) and commits nothing"))
def _resolves(scene, whose):
    acts(scene, "worker", lambda folder, run: resolve(folder, "of both\n" if whose == "both" else "of the task\n") if merging(folder) else None)


@given(parsers.parse('the worker of task 1 resolves the conflict, commits the merge and writes the new file "{path}"'))
def _resolves_and_writes(scene, path):
    def act(folder, run):
        if merging(folder):
            resolve(folder)
            commit_all(folder)
            leave(folder, "writes", path)
    acts(scene, "worker", act)
    watch_reviews(scene)


@given(parsers.re(r"the worker of task 1 (?P<how>leaves the conflict|stages the conflict with its markers|resolves the conflict and fails) in its first run for it and resolves and commits it in its second"))
def _leaves_conflict(scene, how):
    seen = []

    def act(folder, run):
        if not merging(folder):
            return
        seen.append(run)
        if len(seen) == 2:
            resolve(folder)
            commit_all(folder)
        elif how.startswith("stages"):
            assert MARKER in (Path(folder) / "README.md").read_text()
            git(folder, "add", "README.md")
        elif how.endswith("fails"):
            resolve(folder)
    acts(scene, "worker", act)
    if how.endswith("fails"):
        agent = ctx_of(scene).engine.agent
        answer = agent.answer_of
        agent.answer_of = lambda role, subject, run: ENDS["failed"] if role == "worker" and not seen and merging(folder_of(scene)) else answer(role, subject, run)


# ---- what came of it

def entries(scene):
    return journal(scene.ctx).read()


def worker_starts(scene):
    return [i for i, entry in enumerate(entries(scene)) if entry.get("started") == "worker" and entry.get("handle")]


def prompts_of(scene, role):
    return [prompt for name, subject, prompt in scene.ctx.engine.agent.prompts if (name, subject) == (role, 1)]


def commits(scene):
    return git(folder_of(scene), "rev-list", "HEAD").splitlines()


def kept_ref(folder):
    """The one ref the engine keeps new files in."""
    [ref] = git(folder, "for-each-ref", "--format=%(refname)", REFS).splitlines()
    return ref


@then(parsers.parse('the second prompt of the worker of task 1 names the file "{path}"'))
def _prompt_names(scene, path):
    first, second = prompts_of(scene, "worker")
    assert path not in first and path in second


@then(parsers.parse('the third prompt of the worker of task 1 names the file "{path}" and that ref'))
def _third_prompt(scene, path):
    third = prompts_of(scene, "worker")[2]
    assert path in third and kept_ref(folder_of(scene)) in third


@then(parsers.parse('the second review of task 1 read a head that holds "{path}"'))
def _second_review(scene, path):
    assert path in scene.reviewed[1][1], scene.reviewed


@then(parsers.re(r'the only review of task 1 read a head that (?P<holds>holds|does not hold) "(?P<path>[^"]+)"'))
def _only_review(scene, holds, path):
    assert len(scene.reviewed) == len(reviews(scene)) == 1 and (path in scene.reviewed[0][1]) is (holds == "holds"), scene.reviewed


@then("the prompt of that review names the commit the engine made")
def _review_told(scene):
    [prompt] = prompts_of(scene, "reviewer")
    [kept] = [entry for entry in entries(scene) if entry.get("kept") == "worker"]
    assert kept["commit"] == scene.reviewed[0][0] and kept["commit"] in prompt


@then(parsers.parse('the prompt of the last review of task 1 names the file "{path}" and that ref'))
def _review_told_of_file(scene, path):
    prompt = prompts_of(scene, "reviewer")[-1]
    assert path in prompt and kept_ref(folder_of(scene)) in prompt


@then(parsers.parse('no commit of task 1 holds the file "{path}"'))
def _no_commit_holds(scene, path):
    folder = folder_of(scene)
    assert [commit for commit in commits(scene) if path in git(folder, "ls-tree", "-r", "--name-only", commit).splitlines()] == []


@then(parsers.parse('no commit of task 1 changes the file "{path}"'))
def _no_commit_changes(scene, path):
    assert len(git(folder_of(scene), "log", "--format=%H", "--", path).splitlines()) == 1       # the first commit of the world


@then(parsers.parse('a local ref keeps the file "{path}" of task 1, and a push does not send it'))
def _kept_locally(scene, path):
    folder, remote = folder_of(scene), scene.tmp / "remote.git"
    assert git(folder, "show", f"{kept_ref(folder)}:{path}") == "new"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    git(folder, "remote", "add", "origin", str(remote))
    assert GitAdapter(folder, None, folder, "origin", "sp-{number}").push(folder, None)
    assert [line.split()[1] for line in git(folder, "ls-remote", "origin").splitlines() if REFS in line] == [] != git(folder, "ls-remote", "origin").splitlines()


@then("the process was stopped before the engine looked at the files of the worker")
def _stopped_first(scene):
    assert scene.looks and not any(scene.looks) and not scene.alive, (scene.looks, scene.alive)


@then("the target was merged into task 1 only after the second run of its worker")
def _merged_after(scene):
    starts = worker_starts(scene)
    assert len(starts) == 2, f"the worker was run {len(starts)} times"
    merges = [i for i, entry in enumerate(entries(scene)) if entry.get("started") == "merge base" and i > starts[0]]
    assert merges and min(merges) > starts[1]


class Answered(settings.SettingsLive):
    """The shipped settings of a repository whose questions the orchestrator answers."""

    def setting(self, key):
        return "orchestrator" if key == "questions.answered_by" else super().setting(key)


def ran(scheme, node, result):
    """A round whose role `node` ended its first run with `result`; a question of it was answered by the answering role."""
    before = next(scheme.nodes[edge.from_] for edge in scheme.edges if edge.to == node and edge.when == "passed()" and scheme.nodes[edge.from_].kind == "action")
    walked = [{"step": before.id, "result": before.passes[0], "source": "engine"},
              {"step": node, "result": result, "source": "role", "role": scheme.nodes[node].role, "per": {"threads": ""}}]     # no new comment since
    if result == "ask_owner":
        walked.append({"step": "orchestrator", "result": "answer", "source": "orchestrator", "role": "orchestrator", "answers": node})
    return walked


def decided(scene, result, ahead):
    """`{workflow: (the node that writes code, the decision after its run ended with `result`)}` of every shipped workflow, the target `ahead` commits ahead."""
    live = Answered(scene.loaded, None)
    found = {}
    for workflow, scheme, node in role_nodes(scene):
        if live.writes_code(replay.role_of(node, live)):
            facts = Facts(task=None, head="h", base="main", pr=1, checks="passed", closed=False, base_ahead=ahead)
            [found[workflow]] = [(node.id, one) for one in interpret.decide(scheme, facts, ran(scheme, node.id, result), live)]
    assert set(found) == {"task", "task local", "pr comments"}
    return found


@then("every role node that writes code is run again on the result not committed, and that run spends no round")
def _shipped_again(scene):
    for workflow, (node, decision) in decided(scene, "not committed", 0).items():
        assert isinstance(decision, Step) and decision.name == node and decision.uncounted, (workflow, decision)


@then(parsers.parse('a role node that writes code whose run ended "{result}" is run again before the target that moved is merged'))
def _shipped_waits(scene, result):
    again = {workflow: (node, getattr(decision, "name", decision)) for workflow, (node, decision) in decided(scene, result, 1).items()}
    assert all(node == name for node, name in again.values()), again


@then("the worker of task 1 was run 1 time for the conflict")
def _one_conflict_run(scene):
    assert len([entry for entry in entries(scene) if entry.get("started") == "worker" and entry.get("handle") and entry.get("via") == "conflict"]) == 1


@then("the branch of task 1 holds the merge")
def _holds_merge(scene):
    assert git(folder_of(scene), "rev-list", "--merges", "--count", "HEAD") == "1"
    assert git(folder_of(scene), "status", "--porcelain") == ""


@then("no commit of task 1 holds a conflict marker")
def _no_marker(scene):
    folder = folder_of(scene)
    held = [commit for commit in commits(scene) if MARKER in git(folder, "show", f"{commit}:README.md")]
    assert scene.conflicted and held == []


@then(parsers.parse('the worktree of task 1 still holds the edit of "{path}"'))
def _still_there(scene, path):
    assert git(folder_of(scene), "diff", "HEAD", "--name-only") == path


# ---- a file that appears after the review (`role-failed.feature`)

@when("the engine steps task 1 until its review is recorded")
def _until_reviewed(scene):
    ctx_of(scene)
    step_until(scene, REFERENCE, lambda: bool(reviews(scene)))


@when(parsers.parse('a process the worker left running writes the untracked file "{path}"'))
def _late_write(scene, path):
    write(path)(folder_of(scene), 0)
