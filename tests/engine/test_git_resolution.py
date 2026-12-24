"""`GitAdapter.resolution`: what git says of a resolved conflict. It runs over a real git: the merge and its messages are git's own."""
import pytest

from vataga.engine.adapters.git import GitAdapter
from tests.product.real_git import commit, git


@pytest.fixture
def repo(tmp_path):
    """`main` and `task` over one commit of `shared.txt` and `gone.txt`, `task` checked out."""
    git(tmp_path, "init", "-q", "-b", "main")
    for name in ("shared.txt", "gone.txt"):
        commit(tmp_path, name, "first\n")
    git(tmp_path, "branch", "task")
    return tmp_path


def resolved(repo, of_the_target, path, text):
    """The task writes `path`, `of_the_target` changes `main`; the merge of `main` conflicts and is committed with `text` in `path`. What `resolution` answers, and the base commit."""
    git(repo, "checkout", "-q", "task")
    commit(repo, path, "of the task\n")
    of = git(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "main")
    of_the_target()
    base = git(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "task")
    with pytest.raises(Exception):
        git(repo, "merge", "--no-edit", "main")
    commit(repo, path, text)
    adapter = GitAdapter(repo, "main", repo / "worktrees", "origin", "sp-{number}")
    return adapter.resolution(of, base, git(repo, "rev-parse", "HEAD")), base


def test_the_difference_of_a_content_conflict_holds_the_markers(repo):
    (tree, messages, diff), _ = resolved(repo, lambda: commit(repo, "shared.txt", "of the target\n"), "shared.txt", "of both\n")
    assert "CONFLICT (content): Merge conflict in shared.txt" in messages
    assert "-<<<<<<< " in diff and "-of the target" in diff and "+of both" in diff
    assert git(repo, "cat-file", "-t", tree) == "tree"


def test_a_file_one_side_deleted_shows_in_the_messages(repo):
    def delete():
        git(repo, "rm", "-q", "gone.txt")
        git(repo, "commit", "-q", "-m", "delete")

    (_, messages, diff), base = resolved(repo, delete, "gone.txt", "of the task\n")
    assert f"CONFLICT (modify/delete): gone.txt deleted in {base}" in messages
    assert diff == ""      # kept as git's own merge leaves it: only the message tells
