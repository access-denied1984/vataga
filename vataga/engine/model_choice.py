"""Choosing a model and recording the agent start are one step per machine.

A model rule may read how many agents run (`running`); without this lock two starts read the same count and both take the last place.
"""
import fcntl
from contextlib import contextmanager
from pathlib import Path

LOCK_FILE = "model-choice.lock"


@contextmanager
def locked(root):
    """Hold `<root>/model-choice.lock` exclusively (blocking); `root` is the state root, one per machine."""
    path = Path(root) / LOCK_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield
