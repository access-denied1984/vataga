"""Snapshot worktree status and the Git exclude file formerly written by the engine."""
import subprocess
from pathlib import Path


def snapshot(folder):
    status = subprocess.run(["git", "-C", str(folder), "status", "--ignored", "--porcelain"],
                            check=True, capture_output=True, text=True).stdout
    git_dir = subprocess.run(["git", "-C", str(folder), "rev-parse", "--absolute-git-dir"],
                             check=True, capture_output=True, text=True).stdout.strip()
    exclude = Path(git_dir) / "info" / "exclude"
    return status, exclude.read_bytes() if exclude.exists() else None
