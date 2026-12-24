"""Holds: what a run refused by its provider closes, until when, and how the owner lets it go.

`<state>/holds.json` keeps one entry per key, `<provider>` or `<provider>:<model>`. An entry whose time has passed no longer closes
anything but keeps its `streak`, the row of holds in a row that `hold` grows and `cleared` (a valid result) resets. Only the kinds
whose `run_failures.<kind>.lasts` is `time` or `released` are kept here; a hold of a step lives in the step's journal.
"""
import fcntl
import json
import os
import tempfile
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .journal import state_root
from .settings import FAILURE_KINDS

HOLDS = "holds.json"


@dataclass(frozen=True)
class Hold:
    key: str                  # "<provider>" or "<provider>:<model>"
    kind: str
    reason: str
    until: datetime | None    # None: until the owner releases it
    streak: int
    handle: str | None
    at: datetime


def _path(state):
    return (Path(state) if state is not None else state_root()) / HOLDS


def _read(path):
    try:
        found = json.loads(path.read_text())
    except (FileNotFoundError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def _of(key, row):
    until = row.get("until")
    return Hold(key, row["kind"], row.get("reason", ""), datetime.fromisoformat(until) if until else None, int(row.get("streak", 0)),
                row.get("handle"), datetime.fromisoformat(row["at"]))


def _row(hold):
    return {"kind": hold.kind, "reason": hold.reason, "until": hold.until.isoformat() if hold.until else None, "streak": hold.streak,
            "handle": hold.handle, "at": hold.at.isoformat()}


def _in_force(hold, now_):
    return hold.until is None or now_ < hold.until


class _Locked:
    """The file read and replaced as one step under its lock: several runs end at once and no entry may be lost."""

    def __init__(self, state):
        self.path = _path(state)

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = open(self.path.with_name(HOLDS + ".lock"), "w")
        fcntl.flock(self.lock, fcntl.LOCK_EX)
        self.rows = _read(self.path)
        return self

    def save(self):
        with tempfile.NamedTemporaryFile("w", dir=self.path.parent, prefix=HOLDS + ".", suffix=".tmp", delete=False) as temporary:
            temporary.write(json.dumps(self.rows, indent=1, sort_keys=True))
        os.replace(temporary.name, self.path)

    def __exit__(self, *_):
        self.lock.close()


def key_of(loaded, kind, scope, model):
    """The key a run of `model` that ended as `kind` (with the adapter's `scope`) holds, None when it holds nothing."""
    closes = loaded.value(f"run_failures.{kind}.closes")
    if closes == "nothing":
        return None
    provider, _, _ = model.partition(":")
    return model if (scope or closes) == "model" else provider


def hold(state, loaded, model, failure, handle, now_, started=None):
    """Write the hold `run_failures.<failure kind>` asks for after a run on `model` ended so; the `Hold` now in force on its key, or None
    when it holds nothing or lasts only for the step. `started` is when the refused run began: one that began before the hold now in force
    was written keeps that hold (its streak does not grow; only a later reset time moves its end)."""
    kind = failure.get("kind") if failure.get("kind") in FAILURE_KINDS else "client"
    setting = lambda name: loaded.value(f"run_failures.{kind}.{name}")
    lasts = setting("lasts")
    key = key_of(loaded, kind, failure.get("scope"), model)
    if key is None or lasts == "step":
        return None
    reset = failure.get("retry_after")
    reset = datetime.fromtimestamp(reset, timezone.utc) if reset is not None else None
    with _Locked(state) as held:
        before = _of(key, held.rows[key]) if key in held.rows else None
        if before is not None and started is not None and started < before.at and _in_force(before, now_):
            if reset is None or before.until is None or reset <= before.until:
                return before
            made = Hold(key, before.kind, before.reason, reset, before.streak, before.handle, before.at)
        else:
            streak = (before.streak if before else 0) + 1
            if lasts == "released":
                until = None
            elif reset is not None:
                until = reset
            else:
                seconds = min(setting("pause") * setting("backoff") ** (streak - 1), setting("pause_max"))
                until = now_ + timedelta(seconds=seconds)
            made = Hold(key, kind, (failure.get("detail") or "")[:500], until, streak, handle, now_)
        held.rows[key] = _row(made)
        held.save()
    return made


def held(state, model, now_):
    """The hold on `model` or on its provider still in force (the model's own first), else None."""
    rows = _read(_path(state))
    for key in (model, model.partition(":")[0]):
        if key in rows and _in_force(found := _of(key, rows[key]), now_):
            return found
    return None


def cleared(state, model):
    """A valid result on `model`: the streaks of the holds on it and on its provider go back to 0."""
    if not _path(state).exists():
        return
    with _Locked(state) as held_:
        changed = False
        for key in (model, model.partition(":")[0]):
            if key in held_.rows and held_.rows[key].get("streak"):
                held_.rows[key]["streak"] = 0
                changed = True
        if changed:
            held_.save()


def release(state, key):
    """The owner lets `key` go; False when nothing was held on it."""
    if not _path(state).exists():
        return False
    with _Locked(state) as held_:
        if key not in held_.rows:
            return False
        del held_.rows[key]
        held_.save()
    return True


def providers_held(state):
    """`{key: provider}` of every key kept, in force or not."""
    return {key: key.partition(":")[0] for key in _read(_path(state))}


def all_holds(state, now_):
    """Every hold in force, by key."""
    found = [_of(key, row) for key, row in sorted(_read(_path(state)).items())]
    return [one for one in found if _in_force(one, now_)]
