"""The engine's git adapter on temporary repositories (a bare `origin` and a clone); nothing leaves the temp directory."""
from vataga import shipped
import shutil
import socket
import subprocess
from pathlib import Path

import pytest

from tests.engine.numbered import Numbered
from vataga.engine import ports
from vataga.engine.adapters import git as git_adapter
from vataga.engine.adapters.git import GitAdapter

TASK = ports.Task(number=161, title="Engine git adapter", state="open", status="ready")
BRANCH, BLOCKER = "feat/sp-161/engine-git-adapter", "feat/sp-160/blocker"     # the names the step `branch` journals (`branches.name_of`)


def title_name(loaded):
    """The name the settings' `branch` template gives task 161: the adapter holds no template of it, the engine makes the name."""
    from vataga.engine import branches
    return branches.name_of(161, TASK.title, loaded.repository_value("demo", "branch"), loaded.repository_value("demo", "branch_fallback"))


def prepare(git, branch=BRANCH, number=161, base=None):
    return git.prepare(branch, git.folder(number), base)


def run(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True).stdout.strip()


def commit(cwd, name, text="x\n"):
    (Path(cwd) / name).write_text(text)
    run(cwd, "add", name)
    run(cwd, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-m", f"add {name}")


@pytest.fixture
def world(tmp_path):
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "--bare", "-b", "master", str(origin)], check=True, capture_output=True)
    repo = tmp_path / "repo"
    subprocess.run(["git", "clone", str(origin), str(repo)], check=True, capture_output=True)
    run(repo, "checkout", "-b", "master")
    commit(repo, "a.txt", "one\n")
    run(repo, "push", "origin", "master")
    git = GitAdapter(repo, "master", tmp_path / "work", "origin", "sp-{number}")
    return repo, origin, git


def move_base(repo, name, text="y\n"):
    commit(repo, name, text)
    run(repo, "push", "origin", "master")


def test_prepare_makes_worktree_on_task_branch_and_is_repeatable(world):
    repo, origin, git = world
    folder = prepare(git)
    assert Path(folder).is_dir()
    assert run(folder, "branch", "--show-current") == BRANCH
    assert prepare(git) == folder


def test_the_folder_of_a_fresh_round_has_its_number_after_the_template(world, tmp_path):
    repo, origin, git = world
    assert git.folder(161) == git.folder(161, 1) == str(tmp_path / "work" / "sp-161")
    assert git.folder(161, 2) == str(tmp_path / "work" / "sp-161-r2") and git.folder(161, 3).endswith("sp-161-r3")


def test_base_moved_twice_is_merged_twice_without_agent(world):
    repo, origin, git = world
    folder = prepare(git)
    commit(folder, "mine.txt")
    branch = BRANCH
    assert git.base_ahead(branch) == 0
    move_base(repo, "b1.txt")
    assert git.base_ahead(branch) == 1
    assert git.merge_base(folder) == "merged"
    move_base(repo, "b2.txt")
    assert git.base_ahead(branch) == 1
    assert git.merge_base(folder) == "merged"
    assert git.base_ahead(branch) == 0
    assert (Path(folder) / "b1.txt").exists() and (Path(folder) / "b2.txt").exists()
    assert git.merge_base(folder) == "merged"          # nothing to merge: still merged


def test_base_ahead_of_a_branch_that_does_not_exist_yet_is_zero(world):
    repo, origin, git = world
    assert git.base_ahead(BRANCH) == 0


def test_conflicting_change_is_conflict_and_stays_for_the_agent(world):
    repo, origin, git = world
    folder = prepare(git)
    commit(folder, "a.txt", "mine\n")
    move_base(repo, "a.txt", "theirs\n")
    assert git.merge_base(folder) == "conflict"
    assert git.conflict(BRANCH) is True
    assert git.merge_base(folder) == "conflict"        # still unresolved
    (Path(folder) / "a.txt").write_text("resolved\n")
    run(folder, "add", "a.txt")
    run(folder, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "--no-edit")
    assert git.conflict(BRANCH) is False
    assert git.merge_base(folder) == "merged"


def test_push_with_expected_remote_head(world):
    repo, origin, git = world
    folder = prepare(git)
    commit(folder, "mine.txt")
    assert git.push(folder, None) is True              # new remote branch
    first = run(folder, "rev-parse", "HEAD")
    assert run(origin, "rev-parse", BRANCH) == first
    commit(folder, "more.txt")
    assert git.push(folder, first) is True
    assert run(origin, "rev-parse", BRANCH) == run(folder, "rev-parse", "HEAD")


def test_push_refused_when_remote_head_changed(world, tmp_path):
    repo, origin, git = world
    folder = prepare(git)
    commit(folder, "mine.txt")
    git.push(folder, None)
    first = run(folder, "rev-parse", "HEAD")
    other = tmp_path / "other"
    subprocess.run(["git", "clone", "-b", BRANCH, str(origin), str(other)], check=True, capture_output=True)
    commit(other, "theirs.txt")
    run(other, "push", "origin", BRANCH)
    moved = run(origin, "rev-parse", BRANCH)
    commit(folder, "more.txt")
    with pytest.raises(ports.RemoteMoved):
        git.push(folder, first)
    with pytest.raises(ports.RemoteMoved):
        git.push(folder, None)
    assert run(origin, "rev-parse", BRANCH) == moved


# stderr of `git push` recorded from GitHub (the sandbox repository, git 2.47.3)
RECORDED = Path(__file__).parent / "fixtures" / "git_push"


def pushes(git, folder):
    """Each way the adapter pushes a new commit of the task branch: the plain push and the lease push."""
    first = run(folder, "rev-parse", "HEAD")
    git.push(folder, None)
    commit(folder, "more.txt")
    head = run(folder, "rev-parse", "HEAD")
    return [lambda: git.push(folder, first), lambda: git.push_branch(BRANCH, head, first),
            lambda: git.push_merge(BRANCH, first, head)]


def push_fails_with(monkeypatch, stderr):
    real = git_adapter.run_git

    def fake(cwd, *args):
        if args[0] == "push":
            raise subprocess.CalledProcessError(1, ["git", *args], "", stderr)
        return real(cwd, *args)
    monkeypatch.setattr(git_adapter, "run_git", fake)


@pytest.mark.parametrize("name", ["fetch_first", "non_fast_forward", "stale_info"])
def test_a_recorded_rejection_is_a_push_that_wrote_nothing(world, monkeypatch, tmp_path, name):
    repo, origin, git = world
    folder = prepare(git)
    commit(folder, "mine.txt")
    calls = pushes(git, folder)
    other = tmp_path / "other"                 # the remote moved, as these rejections say
    subprocess.run(["git", "clone", "-b", BRANCH, str(origin), str(other)], check=True, capture_output=True)
    commit(other, "theirs.txt")
    run(other, "push", "origin", BRANCH)
    push_fails_with(monkeypatch, (RECORDED / f"{name}.txt").read_text())
    for call in calls:
        with pytest.raises(ports.RemoteMoved) as caught:
            call()
        assert caught.value.write == "none"


@pytest.mark.parametrize("line", ["! [rejected]", "! [remote rejected]", "(non-fast-forward)", "(stale info)", "(fetch first)",
                                  "protected branch", "GH006", "hook declined"])
def test_each_rejection_line_is_a_push_that_wrote_nothing(world, monkeypatch, line):
    repo, origin, git = world
    folder = prepare(git)
    commit(folder, "mine.txt")
    calls = pushes(git, folder)
    push_fails_with(monkeypatch, f"error: {line}\n")
    for call in calls:
        with pytest.raises((ports.RemoteMoved, ports.PushRefused)) as caught:
            call()
        assert caught.value.write == "none"


def test_a_rejection_of_a_remote_that_did_not_move_is_refused_not_moved(world, monkeypatch):
    repo, origin, git = world
    folder = prepare(git)
    commit(folder, "mine.txt")
    git.push(folder, None)
    first = run(folder, "rev-parse", "HEAD")
    commit(folder, "more.txt")
    head = run(folder, "rev-parse", "HEAD")
    push_fails_with(monkeypatch, "! [remote rejected] x -> x (some rule of the remote)\n")
    for call in (lambda: git.push_branch(BRANCH, head, first), lambda: git.push_merge(BRANCH, first, head)):
        with pytest.raises(ports.PushRefused) as caught:
            call()
        assert caught.value.write == "none"



@pytest.mark.parametrize("line", ["protected branch", "GH006", "hook declined"])
def test_a_rejection_that_names_a_rule_of_the_remote_is_refused_without_reading_the_remote(world, monkeypatch, line):
    repo, origin, git = world
    folder = prepare(git)
    commit(folder, "mine.txt")
    calls = pushes(git, folder)
    push_fails_with(monkeypatch, f"! [remote rejected] x -> x ({line})\n")
    real_run = git_adapter.subprocess.run

    def no_read_after(args, **kwargs):
        assert "ls-remote" not in args or kwargs.get("check"), "the rule names itself: the remote is not read again"
        return real_run(args, **kwargs)

    monkeypatch.setattr(git_adapter.subprocess, "run", no_read_after)
    for call in calls:
        with pytest.raises(ports.PushRefused) as caught:
            call()
        assert caught.value.write == "none"


def test_rejected_push_with_unreadable_remote_does_not_report_moved(world, monkeypatch):
    repo, origin, git = world
    folder = prepare(git)
    commit(folder, "mine.txt")
    calls = pushes(git, folder)
    push_fails_with(monkeypatch, "! [remote rejected] x -> x (some rule)\n")
    real_run = git_adapter.subprocess.run

    def unreadable(args, **kwargs):
        if "ls-remote" in args and not kwargs.get("check"):
            return subprocess.CompletedProcess(args, 1, "", "remote unavailable")
        return real_run(args, **kwargs)

    monkeypatch.setattr(git_adapter.subprocess, "run", unreadable)
    for call in calls:
        with pytest.raises(subprocess.CalledProcessError):
            call()

def test_a_local_ref_git_cannot_write_raises_its_error_and_a_moved_one_is_moved(world):
    repo, origin, git = world
    old = run(repo, "rev-parse", "master")
    tree = run(repo, "rev-parse", "master^{tree}")
    new = run(repo, *git._identity(), "commit-tree", tree, "-p", old, "-m", "merge")
    lock = repo / ".git" / "refs" / "heads" / "master.lock"
    lock.write_text("")
    with pytest.raises(subprocess.CalledProcessError):
        git.apply_merge("master", old, new, repo)
    lock.unlink()
    run(repo, "update-ref", "refs/heads/master", new)
    assert git.apply_merge("master", old, new, repo) == "moved"


def test_a_hook_that_declines_refuses_the_lease_push(world):
    repo, origin, git = world
    folder = prepare(git)
    commit(folder, "mine.txt")
    hook = origin / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    with pytest.raises(ports.PushRefused) as caught:
        git.push_branch(BRANCH, run(folder, "rev-parse", "HEAD"), None)
    assert caught.value.write == "none"


def test_a_push_the_remote_refuses_while_its_branch_did_not_move_is_refused_not_moved(world):
    repo, origin, git = world
    folder, first = published(world)
    commit(folder, "more.txt")
    hook = origin / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\necho no-more-pushes >&2\nexit 1\n")
    hook.chmod(0o755)
    with pytest.raises(ports.PushRefused, match="pre-receive hook declined") as caught:
        git.push(folder, first)
    assert caught.value.write == "none" and run(origin, "rev-parse", BRANCH) == first


def test_a_branch_that_moves_after_the_read_of_a_push_is_moved(world, monkeypatch):
    folder, first = published(world)
    commit(folder, "more.txt")
    real = git_adapter.run_git

    def late(cwd, *args):
        if args[0] == "push":
            by_somebody_else(world)          # between the `ls-remote` of the push and the push itself
        return real(cwd, *args)
    monkeypatch.setattr(git_adapter, "run_git", late)
    with pytest.raises(ports.RemoteMoved):
        world[2].push(folder, first)


def test_a_push_that_finds_no_connection_says_that_nothing_was_written(world):
    repo, origin, git = world
    folder = prepare(git)
    commit(folder, "mine.txt")
    calls = pushes(git, folder)
    with socket.socket() as closed:          # bound, never listening: the connection is refused
        closed.bind(("127.0.0.1", 0))
        run(repo, "remote", "set-url", "--push", "origin", f"http://127.0.0.1:{closed.getsockname()[1]}/x.git")
        for call in calls:                   # the reads still reach the remote, the push does not
            with pytest.raises(ports.PushUnknown) as caught:
                call()
            assert caught.value.write == "none"


def test_the_checks_before_a_push_raise_without_pushing(world, monkeypatch):
    repo, origin, git = world
    folder = prepare(git)
    commit(folder, "mine.txt")
    git.push(folder, None)
    first = run(folder, "rev-parse", "HEAD")
    commit(folder, "more.txt")
    head = run(folder, "rev-parse", "HEAD")
    push_fails_with(monkeypatch, "")          # a push here would raise PushUnknown
    name = BRANCH
    for call in (lambda: git.push(folder, None), lambda: git.push_branch(name, head, None),
                 lambda: git.push_branch(name, run(repo, "rev-parse", "master"), first)):     # not a descendant
        with pytest.raises(ports.RemoteMoved) as caught:
            call()
        assert caught.value.write == "none"


def test_cleanup_removes_worktree_and_branch(world):
    repo, origin, git = world
    folder = prepare(git)
    commit(folder, "mine.txt")
    git.remove(BRANCH, git.folder(161))
    assert not Path(folder).exists()
    assert BRANCH not in run(repo, "branch", "--list")
    git.remove(BRANCH, git.folder(161))                                   # repeatable


def test_remove_deletes_task_tmp(world, tmp_path, monkeypatch):
    from vataga.engine import adapter_agent, journal
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    repo, origin, git = world
    folder = prepare(git)
    other = tmp_path / "elsewhere"
    other.mkdir()
    mine, theirs = (adapter_agent.tmp_of(journal.state_root(), str(path)) for path in (folder, other))
    for tmp in (mine, theirs):
        tmp.mkdir(parents=True)
        (tmp / "scratch").write_text("x")
    git.remove(BRANCH, git.folder(161))
    assert not mine.exists() and theirs.exists()          # only this task's temporary folder goes with it
    git.remove(BRANCH, git.folder(161))                                      # repeatable


def test_setup_marker_removed_with_worktree(world, tmp_path, monkeypatch):
    from vataga.engine import adapter_agent, journal
    repo, origin, git = world
    folder = prepare(git)
    mine = adapter_agent.setup_marker_of(journal.state_root(), str(folder))
    mine.parent.mkdir(parents=True)
    mine.write_text("digest")
    git.remove(BRANCH, folder)
    assert not mine.exists()


def test_facts_carry_base_ahead_and_conflict(world):
    repo, origin, git = world

    class Tracker(Numbered):
        def task(self, number): return TASK

    class Host:
        def pr_for_branch(self, branch): return None
        def branch_head(self, branch): return "abc"
        def checks(self, head): return "none"
        def default_branch(self): return "master"

    folder = prepare(git)
    commit(folder, "a.txt", "mine\n")
    move_base(repo, "a.txt", "theirs\n")
    facts = ports.read_facts(Tracker(), Host(), 161, BRANCH, git=git)
    assert (facts.base_ahead, facts.conflict) == (1, False)
    git.merge_base(folder)
    facts = ports.read_facts(Tracker(), Host(), 161, BRANCH, git=git)
    assert facts.conflict is True
    assert ports.read_facts(Tracker(), Host(), 161, None, git=git).base_ahead == 0


# ---- the adapter is built from the repository settings

def load(tmp_path, monkeypatch, engine, machine=""):
    from vataga.engine import settings
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    (tmp_path / "engine.toml").write_text(machine + engine.replace("[repositories.demo]\n", ""))   # the machine layer
    return settings.load("demo", tmp_path / "machine.toml", shipped=shipped.DIR)


def test_connect_reads_path_base_root_templates_and_remote_from_settings(world, tmp_path, monkeypatch):
    from vataga.engine.adapters import git as git_module
    repo = world[0]
    loaded = load(tmp_path, monkeypatch,
                  '[repositories.demo]\nbase = "master"\nbranch = "work/{number}-{slug}"\nfolder = "t{number}"\n'
                  'remote = "origin"\n',
                  f'[repositories.demo]\npath = "{repo}"\nworktrees = "{tmp_path / "trees"}"\n')
    git = git_module.connect(loaded, "demo")
    assert git.repo == repo and git.base == "master" and git.remote == "origin"
    assert title_name(loaded) == "work/161-engine-git-adapter"
    assert git.folder(161) == str(tmp_path / "trees" / "t161")
    assert Path(prepare(git)) == tmp_path / "trees" / "t161"


def test_connect_defaults_are_the_shipped_values_and_a_base_is_not_asked_of_the_code_host(world, tmp_path, monkeypatch):
    from vataga.engine.adapters import git as git_module
    repo = world[0]
    loaded = load(tmp_path, monkeypatch, "", f'[repositories.demo]\npath = "{repo}"\n')

    class Host:
        def default_branch(self): raise AssertionError("asked")

    git = git_module.connect(loaded, "demo", Host())
    assert git.base is None and git.remote == "origin"
    assert title_name(loaded) == "feat/sp-161/engine-git-adapter"
    assert git.folder(161) == str(repo.parent / "repo-worktrees" / "sp-161")


def test_connect_without_a_base_has_none_and_asks_no_host(world, tmp_path, monkeypatch):
    """The target is resolved per task by `targets` and journalled; the adapter holds no guess of it."""
    from vataga.engine.adapters import git as git_module
    loaded = load(tmp_path, monkeypatch, "", f'[repositories.demo]\npath = "{world[0]}"\n')
    assert git_module.connect(loaded, "demo").base is None


@pytest.mark.parametrize("key,value", [
    ("branch", "work/{slug}"), ("branch", "work/{number}-{id}"), ("branch", "work/{number"),
    ("folder", "shared"), ("folder", "t{number}-{slug}"), ("folder", "{id}-{number}")])
def test_a_bad_template_is_a_settings_error_naming_the_key(tmp_path, monkeypatch, key, value):
    from vataga.engine import settings
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    (tmp_path / "engine.toml").write_text(f'[repositories.demo]\n{key} = "{value}"\n')
    with pytest.raises(settings.SettingsError, match=f"repositories.demo.{key}"):
        settings.load("demo", tmp_path / "machine.toml", shipped=shipped.DIR)


def test_a_bad_shipped_style_template_is_refused_in_the_repository_defaults_too(tmp_path, monkeypatch):
    from vataga.engine import settings
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    (tmp_path / "engine.toml").write_text('[repository_defaults]\nfolder = "same"\n')
    with pytest.raises(settings.SettingsError, match="repository_defaults.folder"):
        settings.load("demo", tmp_path / "machine.toml", shipped=shipped.DIR)


def test_the_shipped_settings_alone_give_the_shipped_rules(world, tmp_path, monkeypatch):
    from vataga.engine import settings
    from vataga.engine.adapters import github as github_module, git as git_module
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    (tmp_path / "engine.toml").write_text(f'[repositories.demo]\npath = "{world[0]}"\nbase = "master"\n'
                                          'tracker = "github:o/n"\n')
    loaded = settings.load("demo", tmp_path / "machine.toml", shipped=shipped.DIR)
    git = git_module.connect(loaded, "demo")
    assert title_name(loaded) == "feat/sp-161/engine-git-adapter"
    assert Path(git.folder(161)).name == "sp-161" and git.remote == "origin"
    tracker, host = github_module.connect(loaded, "demo")
    assert tracker.prefix == "status/" and host.merge_method == "merge"
    assert loaded.layer("repository_defaults.remote") == "shipped"


def test_no_constant_of_the_shipped_rules_is_left_in_the_adapters():
    from vataga.engine.adapters import github as github_module, git as git_module
    for module, names in ((git_module, ("BRANCH", "FOLDER", "REMOTE")), (github_module, ("STATUS_PREFIX", "MERGE_METHOD"))):
        assert not [n for n in names if hasattr(module, n)]


def test_a_stacked_task_starts_from_its_blockers_branch_and_counts_and_merges_that_base(world):
    repo, origin, git = world
    blocker = ports.Task(number=160, title="Blocker", state="open", status="ready")
    folder = prepare(git, BLOCKER, 160)
    commit(folder, "first.txt")
    run(folder, "push", "origin", f"HEAD:refs/heads/{BLOCKER}")
    mine = prepare(git, BRANCH, 161, BLOCKER)
    assert (Path(mine) / "first.txt").exists()                      # branched from the blocker's branch, not master
    commit(mine, "second.txt")
    assert git.base_ahead(BRANCH, BLOCKER) == 0
    commit(folder, "more.txt")
    run(folder, "push", "origin", f"HEAD:refs/heads/{BLOCKER}")
    assert git.base_ahead(BRANCH, BLOCKER) == 1
    assert git.merge_base(mine, BLOCKER) == "merged" and (Path(mine) / "more.txt").exists()


def test_worktree_makes_one_folder_per_branch_and_reuses_it(world, tmp_path):
    repo, origin, git = world
    folder = git.worktree("feat/x", str(tmp_path / "work" / "pr-1"), None)
    assert Path(folder).is_dir() and run(folder, "branch", "--show-current") == "feat/x"
    assert run(folder, "rev-parse", "HEAD") == run(repo, "rev-parse", "origin/master")      # from the remote's base when it has no such branch
    again = git.worktree("feat/x", str(tmp_path / "work" / "other"), None)
    assert again == folder and not (tmp_path / "work" / "other").exists()


def test_worktree_starts_from_the_remote_branch_or_from_start(world, tmp_path):
    repo, origin, git = world
    run(repo, "checkout", "-q", "-b", "feat/y")
    commit(repo, "y.txt")
    run(repo, "push", "-q", "origin", "feat/y")
    run(repo, "checkout", "-q", "master")
    run(repo, "branch", "-D", "feat/y")
    folder = git.worktree("feat/y", "pr-2", None)         # a relative folder is under the worktrees directory
    assert folder == str(tmp_path / "work" / "pr-2") and (Path(folder) / "y.txt").exists()
    assert not (Path(git.worktree("feat/z", "pr-3", "origin/master")) / "y.txt").exists()


def test_worktree_reuses_a_branch_whose_registered_folder_is_gone(world, tmp_path):
    repo, origin, git = world
    gone = git.worktree("feat/x", str(tmp_path / "work" / "a"), None)
    shutil.rmtree(gone)        # deleted by hand: git still lists it, with the branch checked out
    folder = git.worktree("feat/x", str(tmp_path / "work" / "b"), None, fetch=False)
    assert folder == str(tmp_path / "work" / "b") and run(folder, "branch", "--show-current") == "feat/x"


def test_worktree_moves_the_branch_to_a_detached_head_ahead_of_it(world, tmp_path):
    repo, origin, git = world
    folder = git.worktree("feat/x", str(tmp_path / "work" / "a"), None)
    run(folder, "checkout", "-q", "--detach")
    commit(folder, "ahead.txt")
    head = run(folder, "rev-parse", "HEAD")
    assert git.worktree("feat/x", str(tmp_path / "work" / "a"), None, fetch=False) == folder
    assert run(folder, "branch", "--show-current") == "feat/x" and run(repo, "rev-parse", "feat/x") == head
    assert (Path(folder) / "ahead.txt").exists()


def test_worktree_checks_the_branch_out_in_a_detached_folder_that_is_not_ahead(world, tmp_path):
    repo, origin, git = world
    folder = git.worktree("feat/x", str(tmp_path / "work" / "a"), None)
    commit(folder, "own.txt")
    head = run(repo, "rev-parse", "feat/x")
    run(folder, "checkout", "-q", "--detach", "HEAD~1")        # behind the branch: the branch keeps its commit
    assert git.worktree("feat/x", str(tmp_path / "work" / "a"), None, fetch=False) == folder
    assert run(folder, "branch", "--show-current") == "feat/x" and run(repo, "rev-parse", "feat/x") == head


def test_worktree_refuses_a_detached_head_that_diverged_from_the_branch(world, tmp_path):
    repo, origin, git = world
    folder = git.worktree("feat/x", str(tmp_path / "work" / "a"), None)
    commit(folder, "own.txt")
    run(folder, "checkout", "-q", "--detach", "HEAD~1")
    commit(folder, "other.txt")
    with pytest.raises(ValueError, match="diverged"):
        git.worktree("feat/x", str(tmp_path / "work" / "a"), None, fetch=False)


def fake_pull(repo, origin):
    """A commit of `refs/pull/1/head` in the origin that no branch there holds, as GitHub keeps a fork's PR."""
    run(repo, "checkout", "-q", "-b", "from-fork")
    commit(repo, "fork.txt")
    sha = run(repo, "rev-parse", "HEAD")
    run(repo, "push", "-q", "origin", f"{sha}:refs/pull/1/head")
    run(repo, "checkout", "-q", "master")
    run(repo, "branch", "-D", "from-fork")
    return sha


def test_checkout_commit_gives_a_detached_worktree_at_the_commit(world, tmp_path):
    repo, origin, git = world
    sha = fake_pull(repo, origin)
    folder = git.checkout_commit("pull/1/head", sha, str(tmp_path / "work" / "review-1"))
    assert run(folder, "rev-parse", "HEAD") == sha and run(folder, "branch", "--show-current") == ""
    assert (Path(folder) / "fork.txt").exists()
    assert git.checkout_commit("pull/1/head", sha, folder) == folder       # repeated: the same


def test_checkout_commit_refuses_a_commit_the_ref_does_not_hold(world, tmp_path):
    repo, origin, git = world
    fake_pull(repo, origin)
    with pytest.raises(ValueError, match="0{40}"):
        git.checkout_commit("pull/1/head", "0" * 40, str(tmp_path / "work" / "review-1"))
    assert not (tmp_path / "work" / "review-1").exists()


def test_changed_paths_three_dot(world):
    repo, origin, git = world
    run(repo, "checkout", "-b", "feat")
    (repo / "a").mkdir()
    commit(repo, "a/x.js")
    run(repo, "checkout", "master")
    commit(repo, "later.txt")       # the base moved on: its own change is not the branch's
    assert git.changed_paths("master", "feat") == ["a/x.js"]


def test_changed_lines_are_the_ranges_of_both_sides_of_the_hunks(world):
    repo, origin, git = world
    commit(repo, "f.txt", "".join(f"line {n}\n" for n in range(1, 21)))
    run(repo, "checkout", "-b", "feat")
    text = [f"line {n}\n" for n in range(1, 21)]
    text[4:6] = ["five\n", "six\n", "six and a half\n"]      # lines 5-6 become three lines (5-7)
    del text[-1]                                             # the last line goes
    commit(repo, "f.txt", "".join(text))
    run(repo, "checkout", "master")
    commit(repo, "later.txt")
    assert git.changed_lines("master", "feat", "f.txt") == [(5, 6), (5, 7), (20, 20)]
    assert git.changed_lines("master", "feat", "a.txt") == []


def test_changed_lines_of_a_pure_insertion_are_its_lines_in_the_head_only(world):
    repo, origin, git = world
    run(repo, "checkout", "-b", "feat")
    commit(repo, "a.txt", "one\ntwo\nthree\n")
    assert git.changed_lines("master", "feat", "a.txt") == [(2, 3)]


def test_commits_ahead_of_the_remote_branch(world):
    repo, origin, git = world
    folder = prepare(git)
    branch = BRANCH
    commit(folder, "pushed.txt")
    git.push(folder, None)
    assert git.commits_ahead(branch) == 0
    commit(folder, "one.txt")
    commit(folder, "two.txt")
    assert git.commits_ahead(branch) == 2


def test_commits_ahead_without_a_remote_branch_counts_since_the_base(world):
    repo, origin, git = world
    move_base(repo, "base.txt")
    folder = prepare(git)
    commit(folder, "mine.txt")
    assert git.commits_ahead(BRANCH) == 1
    assert git.commits_ahead(BRANCH, "master") == 1


def test_commits_ahead_without_a_remote_branch_counts_from_a_local_base(world):
    repo, origin, git = world
    commit(repo, "local-only.txt")           # the local master is one past the remote one
    folder = git.worktree(BRANCH, git.folder(161), "master", fetch=False)
    commit(folder, "mine.txt")
    assert git.commits_ahead(BRANCH, "master", "local") == 1


def test_commits_ahead_leaves_out_what_another_remote_branch_holds(world):
    repo, origin, git = world
    blocker = git.worktree("blocker", "blocker", "origin/master")
    commit(blocker, "theirs.txt")
    git.push(blocker, None)
    folder = git.worktree(BRANCH, git.folder(161), "blocker")
    commit(folder, "mine.txt")
    assert git.commits_ahead(BRANCH, "master") == 1


def test_commits_ahead_without_a_worktree_is_none(world):
    repo, origin, git = world
    run(repo, "branch", "loose")
    assert git.commits_ahead("loose") is None and git.commits_ahead("no-such-branch") is None


def test_exists_asks_the_remote(world):
    repo, origin, git = world
    run(repo, "branch", "only-here")
    assert git.exists("master") and not git.exists("only-here")


def test_git_exists_remote_branch_is_a_read(world):
    from vataga.engine.writes import scopes
    repo, origin, git = world
    run(repo, "branch", "only-here")
    assert git.exists("master") is True
    assert git.exists("only-here") is False
    assert git.exists("no-such-branch") is False
    assert "exists" in vars(ports.Git)
    assert "exists" in scopes.READS["git"]


def test_clean_removes_untracked_files_and_lists_them(world):
    repo, _, git = world
    (repo / "tests" / "__pycache__").mkdir(parents=True)
    (repo / "tests" / "__pycache__" / "x.pyc").write_text("x")
    (repo / "uv.lock").write_text("x")
    assert git.clean(str(repo), [".vataga"]) == ["tests/__pycache__/x.pyc", "uv.lock"]
    assert not (repo / "uv.lock").exists() and not (repo / "tests" / "__pycache__").exists()
    assert git.clean(str(repo), [".vataga"]) == []


def test_clean_keeps_ignored_files_the_kept_paths_and_tracked_edits(world):
    repo, _, git = world
    (repo / ".gitignore").write_text(".venv\n")
    run(repo, "add", ".gitignore")
    run(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-m", "ignore")
    (repo / ".venv" / "bin").mkdir(parents=True)
    (repo / ".venv" / "bin" / "python").write_text("x")
    (repo / ".vataga").mkdir()
    (repo / ".vataga" / "log").write_text("x")
    (repo / "a.txt").write_text("edited\n")
    (repo / "stray").write_text("x")
    assert git.clean(str(repo), [".vataga"]) == ["stray"]
    assert (repo / ".venv" / "bin" / "python").exists() and (repo / ".vataga" / "log").exists()
    assert (repo / "a.txt").read_text() == "edited\n"


def test_checkout_commit_without_fetch_waits_when_the_ref_is_missing(world, tmp_path):
    repo, origin, git = world
    sha = fake_pull(repo, origin)
    with pytest.raises(ports.NotFetched):
        git.checkout_commit("pull/1/head", sha, str(tmp_path / "work" / "review-1"), fetch=False)


def test_checkout_commit_without_fetch_waits_when_the_ref_holds_an_older_head(world, tmp_path):
    repo, origin, git = world
    old = fake_pull(repo, origin)
    run(repo, "update-ref", f"{git_adapter.FETCHED}/pull/1/head", old)
    run(repo, "checkout", "-q", "--detach", "master")
    commit(repo, "newer.txt")
    new = run(repo, "rev-parse", "HEAD")
    run(repo, "checkout", "-q", "master")
    with pytest.raises(ports.NotFetched):
        git.checkout_commit("pull/1/head", new, str(tmp_path / "work" / "review-1"), fetch=False)
    run(repo, "update-ref", f"{git_adapter.FETCHED}/pull/1/head", new)
    assert git.checkout_commit("pull/1/head", new, str(tmp_path / "work" / "review-1"), fetch=False)


# ---- keep_work and conflict

REF = "refs/vataga/left/h1"


def kept_world(world):
    repo, origin, git = world
    folder = prepare(git)
    return git, folder


def test_keep_work_commits_changes_and_staged_files_and_puts_new_files_into_the_ref(world):
    git, folder = kept_world(world)
    (Path(folder) / "a.txt").write_text("changed\n")
    (Path(folder) / "staged.py").write_text("s\n")
    run(folder, "add", "staged.py")
    (Path(folder) / "sub").mkdir()
    (Path(folder) / "sub" / "new.log").write_text("n\n")
    kept = git.keep_work(folder, BRANCH, "wip: kept", REF)
    assert kept.paths == 2 and kept.left == ("sub/new.log",) and kept.ref == REF and kept.commit == run(folder, "rev-parse", "HEAD")
    assert run(folder, "show", "--name-only", "--format=", "HEAD").splitlines() == ["a.txt", "staged.py"]
    assert run(folder, "show", f"{REF}:sub/new.log") == "n"
    assert (Path(folder) / "sub" / "new.log").exists()        # the engine removes it, after the journal
    assert "sub/new.log" not in run(folder, "ls-tree", "-r", "--name-only", "HEAD")


def test_keep_work_leaves_ignored_files_the_engine_folder_and_a_repository_of_its_own(world):
    git, folder = kept_world(world)
    (Path(folder) / ".gitignore").write_text("*.pyc\n")
    run(folder, "add", ".gitignore")
    (Path(folder) / "x.pyc").write_text("x")
    (Path(folder) / ".vataga").mkdir()
    (Path(folder) / ".vataga" / "result.json").write_text("{}")
    (Path(folder) / "inner").mkdir()
    run(Path(folder) / "inner", "init", "-q")
    kept = git.keep_work(folder, BRANCH, "wip", REF)
    assert kept.left == () and kept.ref is None and kept.paths == 1
    assert run(folder, "for-each-ref", "refs/vataga") == ""


def test_discard_restores_tracked_files_removes_untracked_ones_and_counts_them(world):
    git, folder = kept_world(world)
    (Path(run(folder, "rev-parse", "--git-common-dir")) / "info").mkdir(exist_ok=True)
    with (Path(run(folder, "rev-parse", "--git-common-dir")) / "info" / "exclude").open("a") as out:
        out.write("*.pyc\n.vataga\n")
    (Path(folder) / "a.txt").write_text("changed\n")
    (Path(folder) / "staged.py").write_text("s\n")
    run(folder, "add", "staged.py")
    (Path(folder) / "sub").mkdir()
    (Path(folder) / "sub" / "new.log").write_text("n\n")
    (Path(folder) / "x.pyc").write_text("x")
    (Path(folder) / ".vataga").mkdir()
    (Path(folder) / ".vataga" / "result.json").write_text("{}")
    assert git.discard(folder) == 3
    assert run(folder, "status", "--porcelain", "--untracked-files=all") == ""
    assert (Path(folder) / "x.pyc").exists() and (Path(folder) / ".vataga" / "result.json").exists() and not (Path(folder) / "sub").exists()
    assert (Path(folder) / "a.txt").read_text() != "changed\n"
    assert git.discard(folder) == 0


def test_discard_leaves_the_paths_that_were_dirty_before_the_run(world):
    git, folder = kept_world(world)
    (Path(folder) / "b.txt").write_text("b\n")
    run(folder, "add", "b.txt")
    run(folder, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "b")
    (Path(folder) / "a.txt").write_text("dirty before\n")
    (Path(folder) / "old.py").write_text("old\n")
    found = git.status_outside(folder, ".vataga")
    (Path(folder) / "b.txt").write_text("run\n")
    (Path(folder) / "new.py").write_text("n\n")
    (Path(folder) / "a.txt").write_text("dirty before and the run\n")      # a path dirty before is not the run's to restore
    assert git.discard(folder, found) == 2
    assert (Path(folder) / "a.txt").read_text() == "dirty before and the run\n" and (Path(folder) / "old.py").exists()
    assert (Path(folder) / "b.txt").read_text() == "b\n" and not (Path(folder) / "new.py").exists()
    assert git.discard(folder, found) == 0


@pytest.mark.parametrize("staged", [False, True])
def test_discard_leaves_a_repository_of_its_own_and_does_not_count_it(world, staged):
    git, folder = kept_world(world)
    (Path(folder) / "old.py").write_text("old\n")
    found = git.status_outside(folder, ".vataga")
    nested = Path(folder) / "nested"
    subprocess.run(["git", "init", "-q", str(nested)], check=True)
    (nested / "f").write_text("f\n")
    run(nested, "add", "f")
    run(nested, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "f")
    if staged:
        run(folder, "add", "nested")
    (Path(folder) / "new.py").write_text("n\n")
    assert git.discard(folder, found) == (2 if staged else 1)      # staged: the run's entry in the index goes
    assert (nested / "f").exists() and not (Path(folder) / "new.py").exists()
    assert git.discard(folder, found) == 0


def test_discard_takes_a_path_literally_not_as_a_glob(world):
    git, folder = kept_world(world)
    (Path(folder) / "b.txt").write_text("one\n")
    run(folder, "add", "b.txt")
    run(folder, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "b")
    (Path(folder) / "b.txt").write_text("dirty before\n")
    found = git.status_outside(folder, ".vataga")
    (Path(folder) / "[ab].txt").write_text("run\n")      # untracked: no exact entry, so a glob would reach a.txt and b.txt
    assert git.discard(folder, found) == 1
    assert not (Path(folder) / "[ab].txt").exists()
    assert run(folder, "status", "--porcelain", "--untracked-files=all") == "M b.txt"      # `run` strips the leading space


def test_keep_work_adds_to_the_ref_and_makes_no_commit_for_new_files_alone(world):
    git, folder = kept_world(world)
    (Path(folder) / "one.txt").write_text("1\n")
    first = git.keep_work(folder, BRANCH, "wip", REF)
    assert first.commit is None and first.paths == 0
    (Path(folder) / "one.txt").unlink()
    (Path(folder) / "two.txt").write_text("2\n")
    git.keep_work(folder, BRANCH, "wip", REF)
    assert run(folder, "ls-tree", "--name-only", REF).splitlines() == ["one.txt", "two.txt"]


def test_keep_work_takes_the_name_of_a_new_file_literally_not_as_a_pathspec(world):
    git, folder = kept_world(world)
    (Path(folder) / ".vataga").mkdir()
    (Path(folder) / ".vataga" / "result.json").write_text("{}")
    (Path(folder) / "*").write_text("star\n")
    (Path(folder) / ":notes").write_text("colon\n")
    kept = git.keep_work(folder, BRANCH, "wip", REF)
    assert kept.left == ("*", ":notes")
    assert run(folder, "ls-tree", "-r", "--name-only", REF).splitlines() == ["*", ":notes"]


def test_keep_work_ends_an_open_merge_and_is_none_on_another_branch(world):
    repo, origin, git = world
    folder = prepare(git)
    move_base(repo, "b.txt")
    run(folder, "fetch", "origin")
    run(folder, "-c", "user.name=t", "-c", "user.email=t@t", "merge", "--no-commit", "--no-ff", "origin/master")
    assert git.conflict(BRANCH)
    assert git.keep_work(folder, "other", "wip", REF) is None and git.conflict(BRANCH)
    kept = git.keep_work(folder, BRANCH, "wip", REF)
    assert kept.commit and not git.conflict(BRANCH) and run(folder, "rev-list", "--merges", "--count", "HEAD") == "1"


@pytest.mark.parametrize("what", ["unmerged", "marker", "hook"])
def test_keep_work_fails_with_nothing_committed(world, what):
    repo, origin, git = world
    folder = prepare(git)
    before = run(folder, "rev-parse", "HEAD")
    if what == "unmerged":
        commit(repo, "a.txt", "theirs\n")
        run(repo, "push", "origin", "master")
        commit(folder, "a.txt", "ours\n")
        run(folder, "fetch", "origin")
        subprocess.run(["git", "-C", str(folder), "-c", "user.name=t", "-c", "user.email=t@t", "merge", "origin/master"], capture_output=True)
    elif what == "marker":
        (Path(folder) / "a.txt").write_text("<<<<<<< ours\nx\n=======\ny\n>>>>>>> theirs\n")
    else:
        (Path(folder) / "a.txt").write_text("edited\n")
        hook = Path(run(folder, "rev-parse", "--git-path", "hooks/pre-commit"))
        hook = hook if hook.is_absolute() else Path(folder) / hook
        hook.parent.mkdir(parents=True, exist_ok=True)
        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
    head = run(folder, "rev-parse", "HEAD")
    with pytest.raises(ports.KeepFailed) as failed:
        git.keep_work(folder, BRANCH, "wip", REF)
    assert failed.value.why and run(folder, "rev-parse", "HEAD") == head and run(folder, "for-each-ref", "refs/vataga") == ""
    assert before  # the folder was prepared on a commit


def test_conflict_is_true_while_a_merge_is_open_resolved_or_not(world):
    repo, origin, git = world
    folder = prepare(git)
    assert not git.conflict(BRANCH)
    commit(repo, "a.txt", "theirs\n")
    run(repo, "push", "origin", "master")
    commit(folder, "a.txt", "ours\n")
    run(folder, "fetch", "origin")
    subprocess.run(["git", "-C", str(folder), "-c", "user.name=t", "-c", "user.email=t@t", "merge", "origin/master"], capture_output=True)
    assert git.conflict(BRANCH)
    (Path(folder) / "a.txt").write_text("both\n")
    run(folder, "add", "a.txt")
    assert git.conflict(BRANCH)
    run(folder, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--no-edit")
    assert not git.conflict(BRANCH)


def test_discard_restores_the_source_of_a_rename_the_run_made(world):
    git, folder = kept_world(world)
    (Path(folder) / "old.py").write_text("old\n")
    found = git.status_outside(folder, ".vataga")
    before = (Path(folder) / "a.txt").read_text()
    run(folder, "mv", "a.txt", "moved.txt")
    assert git.discard(folder, found) == 1
    assert (Path(folder) / "a.txt").read_text() == before and not (Path(folder) / "moved.txt").exists()
    assert git.status_outside(folder, ".vataga") == ["old.py"]


def test_discard_leaves_a_rename_staged_before_the_run(world):
    git, folder = kept_world(world)
    run(folder, "mv", "a.txt", "moved.txt")
    found = git.status_outside(folder, ".vataga")
    (Path(folder) / "new.py").write_text("n\n")
    assert git.discard(folder, found) == 1
    assert (Path(folder) / "moved.txt").exists() and not (Path(folder) / "a.txt").exists()


def test_discard_restores_the_source_of_a_rename_git_sees_in_the_worktree(world):
    git, folder = kept_world(world)
    (Path(folder) / "old.py").write_text("old\n")
    found = git.status_outside(folder, ".vataga")
    before = (Path(folder) / "a.txt").read_text()
    (Path(folder) / "a.txt").rename(Path(folder) / "moved.txt")
    run(folder, "add", "-N", "moved.txt")
    assert git.discard(folder, found) == 1
    assert (Path(folder) / "a.txt").read_text() == before and not (Path(folder) / "moved.txt").exists()
    assert git.status_outside(folder, ".vataga") == ["old.py"]


# ---- `take_in`: what the remote branch has is taken in before a push

def published(world, name="mine.txt"):
    """The worktree of the task branch with one commit of its own, pushed; `(folder, head)`."""
    repo, origin, git = world
    folder = prepare(git)
    commit(folder, name)
    run(folder, "push", "origin", f"HEAD:refs/heads/{BRANCH}")
    return folder, run(folder, "rev-parse", "HEAD")


def by_somebody_else(world, name="theirs.txt", text="x\n", reset=None):
    """A commit on the remote branch from a clone that is not the engine's (`reset`: a ref the branch is written anew from, forced)."""
    repo, origin, git = world
    other = repo.parent / "other"
    if not other.exists():
        subprocess.run(["git", "clone", "-q", str(origin), str(other)], check=True, capture_output=True)
    run(other, "fetch", "-q", "origin")
    run(other, "checkout", "-q", "-B", "by-hand", reset or f"origin/{BRANCH}")
    commit(other, name, text)
    run(other, "push", "-q", "-f", "origin", f"HEAD:refs/heads/{BRANCH}")
    return run(other, "rev-parse", "HEAD")


def test_take_in_finds_no_remote_branch_missing(world):
    repo, origin, git = world
    folder = prepare(git)
    commit(folder, "mine.txt")
    assert git.take_in(folder, BRANCH, None) == ("missing", None)


def test_take_in_is_current_when_the_remote_has_only_what_the_worktree_has(world):
    repo, origin, git = world
    folder, head = published(world)
    commit(folder, "more.txt")
    assert git.take_in(folder, BRANCH, head) == ("current", head)


def test_take_in_moves_the_worktree_forward_to_a_remote_that_is_ahead(world):
    repo, origin, git = world
    folder, head = published(world)
    theirs = by_somebody_else(world)
    assert git.take_in(folder, BRANCH, head) == ("forward", theirs)
    assert run(folder, "rev-parse", "HEAD") == theirs


def test_take_in_merges_a_remote_that_both_sides_moved(world):
    repo, origin, git = world
    folder, head = published(world)
    theirs = by_somebody_else(world)
    commit(folder, "more.txt")
    mine = run(folder, "rev-parse", "HEAD")
    assert git.take_in(folder, BRANCH, head) == ("merged", theirs)
    assert run(folder, "rev-parse", "HEAD^1") == mine and run(folder, "rev-parse", "HEAD^2") == theirs


def test_take_in_leaves_a_conflict_open_in_the_worktree(world):
    repo, origin, git = world
    folder, head = published(world, "same.txt")
    theirs = by_somebody_else(world, "same.txt", "by hand\n")
    commit(folder, "same.txt", "by worker\n")
    assert git.take_in(folder, BRANCH, head) == ("conflict", theirs)
    assert git.conflict(BRANCH)


def test_take_in_says_rewritten_when_the_remote_lacks_the_head_the_engine_pushed(world):
    repo, origin, git = world
    folder, head = published(world)
    theirs = by_somebody_else(world, reset="origin/master")
    assert git.take_in(folder, BRANCH, head) == ("rewritten", theirs)
    assert run(folder, "rev-parse", "HEAD") == head


def test_take_in_says_dropped_when_the_worktree_lacks_the_head_the_engine_pushed(world):
    repo, origin, git = world
    folder, head = published(world)
    run(folder, "reset", "--hard", "-q", "origin/master")
    commit(folder, "anew.txt")
    anew = run(folder, "rev-parse", "HEAD")
    assert git.take_in(folder, BRANCH, head) == ("dropped", head)
    assert run(folder, "rev-parse", "HEAD") == anew


def test_take_in_goes_on_when_neither_side_holds_the_head_the_engine_pushed(world):
    repo, origin, git = world
    folder, head = published(world)
    theirs = by_somebody_else(world, reset="origin/master")
    run(folder, "reset", "--hard", "-q", "origin/master")
    commit(folder, "anew.txt")
    assert git.take_in(folder, BRANCH, head) == ("merged", theirs)


def test_a_branch_is_unpushed_while_the_remote_lacks_a_commit_of_it(world):
    repo, origin, git = world
    folder = prepare(git)
    assert not git.unpushed(BRANCH)                  # nothing of its own yet
    commit(folder, "mine.txt")
    assert git.unpushed(BRANCH)
    git.push(folder, None)
    assert not git.unpushed(BRANCH)
    commit(folder, "more.txt")
    assert git.unpushed(BRANCH)


def test_a_branch_without_a_worktree_is_still_seen_as_unpushed(world):
    repo, origin, git = world
    folder = prepare(git)
    commit(folder, "mine.txt")
    git.remove(None, folder)
    assert git.unpushed(BRANCH) and not git.unpushed("no-such-branch")


CONTENT = ["remote: error: GH013: Repository rule violations found\nremote: - Push cannot contain secrets\n ! [remote rejected] x -> x (push declined due to repository rule violations)\n",
           "remote: error: GH001: Large files detected.\n ! [remote rejected] x -> x (pre-receive hook declined)\n"]


@pytest.mark.parametrize("text", CONTENT, ids=["secret", "large file"])
def test_a_push_refused_for_what_a_commit_holds_says_so_and_names_the_commits_never_pushed(world, monkeypatch, text):
    repo, origin, git = world
    folder, first = published(world)
    commit(folder, "more.txt")
    held = run(folder, "rev-parse", "--short", "HEAD")
    push_fails_with(monkeypatch, text)
    with pytest.raises(ports.PushContentRefused) as caught:
        git.push(folder, first)
    said = str(caught.value)
    assert caught.value.write == "none" and text.splitlines()[0] in said
    assert held in said and first[:7] not in said.split("never pushed")[1]


@pytest.mark.parametrize("text", ["remote: error: GH013: Repository rule violations found\n ! [remote rejected] x -> x (push declined due to repository rule violations)\n",
                                  "! [remote rejected] x -> x (pre-receive hook declined)\n",
                                  "remote: warning: GH001: Large files detected.\n ! [remote rejected] x -> x (pre-receive hook declined)\n"],
                         ids=["ruleset", "hook", "large file warning"])
def test_a_refusal_that_names_no_content_is_a_plain_one(world, monkeypatch, text):
    repo, origin, git = world
    folder, first = published(world)
    commit(folder, "more.txt")
    push_fails_with(monkeypatch, text)
    with pytest.raises(ports.PushRefused) as caught:
        git.push(folder, first)
    assert not isinstance(caught.value, ports.PushContentRefused)


def test_the_paths_at_a_commit_are_listed(world):
    repo, origin, git = world
    (repo / "deep" / "er").mkdir(parents=True)
    commit(repo, "deep/er/b c.txt")
    commit(repo, "ünï.txt")
    first = run(repo, "rev-parse", "HEAD")
    run(repo, "rm", "-q", "a.txt")
    run(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-m", "drop a.txt")
    (repo / "loose.txt").write_text("not committed\n")
    assert sorted(git.paths_at(first)) == ["a.txt", "deep/er/b c.txt", "ünï.txt"]          # the commit's, not the checkout's
    assert sorted(git.paths_at("HEAD")) == ["deep/er/b c.txt", "ünï.txt"]
    with pytest.raises(subprocess.CalledProcessError):          # an unknown commit is not a commit with no files
        git.paths_at("0" * 40)
