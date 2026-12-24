"""`<state>/problems.json`: one row for each key, read and replaced under the lock of `problems.json.lock`.

The daemon and the core both write it. What a row becomes is decided in `vataga/dispatch`; here is only the file.
"""
import contextlib
import fcntl
import json
import os
import tempfile
from datetime import datetime
from pathlib import Path

from vataga.dispatch.application import problems as cases
from vataga.dispatch.domain.problems import Problem

from .journal import state_root

PROBLEMS = "problems.json"


def _of(row):
    answered_at = row["answered_at"]
    return Problem(row["key"], row["kind"], row["name"], row["reason"], datetime.fromisoformat(row["since"]),
                   datetime.fromisoformat(answered_at) if answered_at else None, tuple(row["waiting"]), row["repair"], row["shown"])


def _row(problem):
    return {"key": problem.key, "kind": problem.kind, "name": problem.name, "reason": problem.reason, "since": problem.since.isoformat(),
            "answered_at": problem.answered_at.isoformat() if problem.answered_at else None, "waiting": list(problem.waiting),
            "repair": problem.repair, "shown": problem.shown}


class File:
    """The store of `vataga.dispatch.application.problems` in one state folder (None: the machine's)."""

    def __init__(self, state=None):
        self.path = (Path(state) if state is not None else state_root()) / PROBLEMS

    def read(self):
        try:
            rows = json.loads(self.path.read_text())
        except (FileNotFoundError, ValueError):
            return {}
        return {key: _of(row) for key, row in rows.items()}

    @contextlib.contextmanager
    def changing(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path.with_name(PROBLEMS + ".lock"), "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            found = self.read()
            before = dict(found)
            yield found
            if found != before:
                self._write({key: _row(problem) for key, problem in found.items()})

    def _write(self, rows):
        with tempfile.NamedTemporaryFile("w", dir=self.path.parent, prefix=PROBLEMS + ".", suffix=".tmp", delete=False) as temporary:
            temporary.write(json.dumps(rows, indent=1, sort_keys=True))
        os.replace(temporary.name, self.path)


def wait(state, key, kind, name, reason, ref, now, settle):
    """A failure of `key` met at `now`, that `ref` waits for (None: no task does); the problem it is."""
    return cases.wait(File(state), key, kind, name, reason, ref, now, settle)


def leave(state, ref, now):
    """`ref` waits for nothing any more."""
    cases.leave(File(state), ref, now)


def answered(state, key, now):
    """What `key` names works again."""
    cases.answered(File(state), key, now)


def open_problems(state):
    return cases.open_problems(File(state))
