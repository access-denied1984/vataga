"""The reads of the Git port the rules check uses (`changed_paths(renames=False)`, `text_at`, `fork_point`), on a real repository: the
product examples run on a fake Git that cannot show how git treats a move."""
from tests.engine.test_git_adapter import commit, run, world  # noqa: F401  (fixture)


def test_a_moved_file_is_its_old_path_and_its_new_path_without_renames_and_only_the_new_one_with_them(world):  # noqa: F811
    repo, origin, git = world
    body = "".join(f"line {n}\n" for n in range(40))
    commit(repo, "old.txt", body)
    run(repo, "push", "origin", "master")
    base = run(repo, "rev-parse", "HEAD")
    run(repo, "checkout", "-b", "feat")
    run(repo, "mv", "old.txt", "new.txt")
    run(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-m", "move")
    head = run(repo, "rev-parse", "HEAD")
    assert git.changed_paths(base, head, renames=False) == ["new.txt", "old.txt"]
    assert git.changed_paths(base, head) == ["new.txt"]
    assert git.changed_paths(base, head, renames=True) == ["new.txt"]


def test_text_at_gives_the_file_at_a_commit_and_none_where_there_is_none(world):  # noqa: F811
    repo, origin, git = world
    first = run(repo, "rev-parse", "HEAD")
    commit(repo, "b.txt", "two\n")
    assert git.text_at(first, "a.txt") == "one\n" and git.text_at("HEAD", "b.txt") == "two\n"
    assert git.text_at(first, "b.txt") is None and git.text_at("HEAD", "nowhere/c.txt") is None and git.text_at("no-such-rev", "a.txt") is None


def test_the_fork_point_is_the_merge_base_of_a_branch_and_the_target_that_moved_on(world):  # noqa: F811
    repo, origin, git = world
    fork = run(repo, "rev-parse", "HEAD")
    run(repo, "checkout", "-b", "feat")
    commit(repo, "f.txt", "f\n")
    head = run(repo, "rev-parse", "HEAD")
    run(repo, "checkout", "master")
    commit(repo, "m.txt", "m\n")
    assert git.fork_point("master", head) == fork == git.fork_point(head, "master")


def test_changed_paths_preserves_unicode_tabs_and_newlines(world):  # noqa: F811
    repo, origin, git = world
    base = run(repo, 'rev-parse', 'HEAD')
    for path in ['café.feature', 'tab\t.feature', 'line\n.feature']:
        commit(repo, path, 'content\n')
    assert set(git.changed_paths(base, 'HEAD', renames=False)) == {'café.feature', 'tab\t.feature', 'line\n.feature'}
