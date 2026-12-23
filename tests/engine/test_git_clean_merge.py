"""Decisions made when validating a merge and advancing a worktree."""
import subprocess
from types import SimpleNamespace

import pytest

from vataga.engine.adapters.git import GitAdapter


@pytest.mark.parametrize(
    ("parents", "merge_code", "made_tree", "actual_tree", "expected"),
    [
        ("merge first second", 0, "tree", "tree", True),
        ("merge second first", 0, "tree", "tree", False),
        ("merge first first", 0, "tree", "tree", False),
        ("merge first second", 0, "tree", "other", False),
        ("merge first second", 1, "conflict", "tree", False),
    ],
)
def test_clean_merge_requires_ordered_parents_and_git_tree(monkeypatch, parents, merge_code, made_tree, actual_tree, expected):
    def git(args, **kwargs):
        command = args[3]
        result = {"rev-list": (0, parents), "merge-tree": (merge_code, made_tree), "rev-parse": (0, actual_tree)}[command]
        return SimpleNamespace(returncode=result[0], stdout=result[1])

    monkeypatch.setattr(subprocess, "run", git)
    adapter = GitAdapter("/repo", "main", "/root", "origin", "{number}")
    assert adapter.clean_merge("merge", "first", "second") is expected


@pytest.mark.parametrize(
    ("dirty", "remote_is_ancestor", "head_is_ancestor", "merge_fails", "expected"),
    [
        (False, False, True, False, "synced"),
        (True, False, True, False, "diverged"),
        (False, True, False, False, "current"),
        (False, False, False, False, "diverged"),
        (False, False, True, True, "diverged"),
    ],
)
def test_sync_branch_observes_tracked_changes_and_ancestry(monkeypatch, dirty, remote_is_ancestor, head_is_ancestor, merge_fails, expected):
    def git(folder, *args):
        if args[0] == "status":
            assert "--untracked-files=no" in args
            return " M tracked" if dirty else ""
        if args[0] == "rev-parse":
            return "head" if args[1] == "HEAD" else "remote"
        if args[0] == "merge" and merge_fails:
            raise subprocess.CalledProcessError(1, args)
        return ""

    monkeypatch.setattr("vataga.engine.adapters.git.run_git", git)
    adapter = GitAdapter("/repo", "main", "/root", "origin", "{number}")
    monkeypatch.setattr(adapter, "_exists", lambda ref: True)
    monkeypatch.setattr(adapter, "_ancestor", lambda a, b: remote_is_ancestor if a == "remote" else head_is_ancestor)
    assert adapter.sync_branch("/worktree", "task", False) == expected
