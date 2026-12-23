"""`Git.clean_merge` and the worktree moved forward over untracked files (ADR 0018, decisions 4 and 6), on temporary repositories."""
from pathlib import Path

from tests.engine.test_git_adapter import BRANCH, commit, move_base, prepare, run, world  # noqa: F401  (fixture)


def merged(world):
    """`(git, folder, head before, merge commit)` of a task branch that took in a moved base."""
    repo, origin, git = world
    folder = prepare(git)
    commit(folder, "own.txt")
    before = run(folder, "rev-parse", "HEAD")
    move_base(repo, "other.txt")
    assert git.merge_base(folder) == "merged"
    return git, folder, before, run(folder, "rev-parse", "HEAD")


def parents(folder, commit_):
    return run(folder, "rev-list", "--parents", "-n", "1", commit_).split()[1:]


def test_a_merge_git_made_without_a_conflict_is_clean(world):
    git, folder, before, made = merged(world)
    first, second = parents(folder, made)
    assert (first, git.clean_merge(made, first, second)) == (before, True)


def test_parents_in_another_order_are_no_clean_merge(world):
    git, folder, before, made = merged(world)
    first, second = parents(folder, made)
    assert not git.clean_merge(made, second, first)


def test_a_commit_with_other_parents_is_no_clean_merge(world):
    git, folder, before, made = merged(world)
    first, second = parents(folder, made)
    assert not git.clean_merge(made, first, first) and not git.clean_merge(before, first, second)


def test_a_merge_whose_files_are_not_the_ones_git_makes_is_no_clean_merge(world):
    git, folder, before, made = merged(world)
    first, second = parents(folder, made)
    (Path(folder) / "added-by-a-hook.txt").write_text("x\n")
    run(folder, "add", "added-by-a-hook.txt")
    run(folder, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "--amend", "--no-edit")
    rewritten = run(folder, "rev-parse", "HEAD")
    assert parents(folder, rewritten) == [first, second] and not git.clean_merge(rewritten, first, second)


def test_a_merge_that_conflicts_is_no_clean_merge(world):
    repo, origin, git = world
    folder = prepare(git)
    commit(folder, "a.txt", "mine\n")
    own = run(folder, "rev-parse", "HEAD")
    move_base(repo, "a.txt", "theirs\n")
    assert git.merge_base(folder) == "conflict"
    commit(folder, "a.txt", "both\n")
    made = run(folder, "rev-parse", "HEAD")
    first, second = parents(folder, made)
    assert first == own and not git.clean_merge(made, first, second)


def test_the_worktree_moves_forward_over_a_file_nobody_committed(world):
    repo, origin, git = world
    folder = prepare(git)
    commit(folder, "own.txt")
    git.push(folder, None)
    run(folder, "fetch", "origin")
    other = Path(repo).parent / "other"
    run(Path(repo).parent, "clone", "-q", str(origin), str(other))
    run(other, "checkout", "-q", BRANCH)
    commit(other, "theirs.txt")
    run(other, "push", "-q", "origin", f"HEAD:{BRANCH}")
    (Path(folder) / "left.txt").write_text("of nobody\n")
    assert git.sync_branch(folder, BRANCH, True) == "synced"
    assert (Path(folder) / "theirs.txt").exists() and (Path(folder) / "left.txt").exists()


def test_the_worktree_with_a_changed_tracked_file_is_not_moved(world):
    repo, origin, git = world
    folder = prepare(git)
    commit(folder, "own.txt")
    git.push(folder, None)
    other = Path(repo).parent / "other"
    run(Path(repo).parent, "clone", "-q", str(origin), str(other))
    run(other, "checkout", "-q", BRANCH)
    commit(other, "theirs.txt")
    run(other, "push", "-q", "origin", f"HEAD:{BRANCH}")
    (Path(folder) / "own.txt").write_text("changed\n")
    assert git.sync_branch(folder, BRANCH, True) == "diverged"
