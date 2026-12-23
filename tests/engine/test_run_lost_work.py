"""`run.settle_lost`: a git failure on the path of a lost run is journalled and the step goes on (ADR 0004 decision 6)."""
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from vataga.engine import run
from tests.engine.test_git_adapter import BRANCH, prepare, world  # noqa: F401
from tests.product.world import LOADED


@pytest.mark.parametrize("role", ["worker", "reviewer"])     # keeps its work; has it discarded
def test_an_index_lock_left_in_the_worktree_is_journalled_and_nothing_is_removed(world, role):
    _, _, git = world
    folder = Path(prepare(git))
    (folder / "a.txt").write_text("changed\n")
    lock = Path(subprocess.run(["git", "-C", str(folder), "rev-parse", "--absolute-git-dir"], check=True,
                               capture_output=True, text=True).stdout.strip()) / "index.lock"
    lock.touch()
    journal = []
    ctx = SimpleNamespace(git=git, branch=BRANCH, loaded=LOADED, engine=SimpleNamespace(repository="repo"),
                          journal=SimpleNamespace(append=journal.append), token="")

    run.settle_lost(ctx, role, role, {"folder": str(folder), "handle": "h1"})

    [entry] = journal
    assert (entry["kept"], entry["handle"], entry["source"]) == (role, "h1", "engine")
    assert "index.lock" in entry["failed"]
    assert lock.exists() and (folder / "a.txt").read_text() == "changed\n"
