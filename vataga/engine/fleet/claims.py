"""The hub's durable claims of authenticated runner reports (C1-C3).

`<state>/fleet/claims.json` keeps, per machine, what its last accepted report said it has begun. It is written
atomically while `admission` is held; readers take no lock. A file that cannot be read, or has another version or
shape, raises `ClaimStoreError`: it is never read as empty.

Its `epochs` list every runner epoch a machine name has reported, in order; all but the last are retired. A record
made under a token the machine no longer has moves to `retired_records` and keeps holding what it held.

Lock order: the poll lock of one machine, then `admission`, then `store.locked`.
"""
import contextlib
import fcntl
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import ContextManager, Literal

from . import store

NAME = "claims.json"
VERSION = 1
SEQUENCED = ("runner_epoch", "poll_seq", "begun_offsets")
EPOCH = re.compile(r"[0-9a-f]{32}")
REFERENCE = re.compile(r"\S*#\S*")
REVOKED = " (revoked)"
HELD = threading.local()        # admission depth of this thread, per state folder


@dataclass(frozen=True)
class Report:
    epoch: str
    seq: int
    begun: tuple[tuple[str, int], ...]


@dataclass(frozen=True)
class Legacy:
    begun: frozenset[str]


@dataclass(frozen=True)
class Recorded:
    epoch: str | None
    seq: int | None
    begun: tuple[tuple[str, int], ...]
    legacy: frozenset[str]
    token_sha256: str


class InvalidClaims(ValueError):
    """A claim field of a poll body is invalid; the message is the field's name."""


class ClaimStoreError(Exception):
    """The claims file cannot be read or written."""


def is_reference(value):
    return type(value) is str and REFERENCE.fullmatch(value) is not None


def parse(body: dict) -> Report | Legacy:
    if not any(key in body for key in SEQUENCED):
        begun = body.get("begun", [])
        if not isinstance(begun, list) or not all(map(is_reference, begun)):
            raise InvalidClaims("begun")
        return Legacy(frozenset(begun))
    for key in SEQUENCED:
        if key not in body:
            raise InvalidClaims(key)
    epoch, seq, offsets = (body[key] for key in SEQUENCED)
    if type(epoch) is not str or not EPOCH.fullmatch(epoch):
        raise InvalidClaims("runner_epoch")
    if type(seq) is not int or seq <= 0:
        raise InvalidClaims("poll_seq")
    if not isinstance(offsets, dict) or not all(is_reference(ref) and type(at) is int and at >= 0 for ref, at in offsets.items()):
        raise InvalidClaims("begun_offsets")
    return Report(epoch, seq, tuple(sorted(offsets.items())))


# locks

@contextlib.contextmanager
def flocked(file):
    file.parent.mkdir(parents=True, exist_ok=True)
    with open(file, "a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


@contextlib.contextmanager
def entered(state):
    depths = HELD.__dict__.setdefault("depths", {})
    key = str(Path(state).resolve())
    if depths.get(key):
        depths[key] += 1
        try:
            yield
        finally:
            depths[key] -= 1
        return
    with flocked(store.folder(state) / ".admission"):
        depths[key] = 1
        try:
            yield
        finally:
            depths[key] = 0


def admission(state) -> ContextManager[None]:
    """Held for claim registration and every lease mutation; re-entrant within one thread."""
    return entered(state)


def poll_lock(state, machine: str) -> ContextManager[None]:
    return flocked(store.folder(state) / "poll" / f"{machine}.lock")


# the file

def checked_record(row):
    """The record when it has the shape `load` promises; raises otherwise."""
    epoch, seq = row["epoch"], row["seq"]
    good = (type(row["token_sha256"]) is str and (epoch is None or type(epoch) is str) and (seq is None or type(seq) is int)
            and isinstance(row["begun"], dict) and all(type(at) is int for at in row["begun"].values())
            and isinstance(row["legacy"], list) and all(type(ref) is str for ref in row["legacy"]))
    if not good:
        raise ValueError("a record of another shape")
    return row


def load(state):
    try:
        data = store.read(store.folder(state), NAME, None)
        if data is None:
            return {"version": VERSION, "machines": {}, "retired_records": [], "epochs": {}}
        if data["version"] != VERSION:
            raise ValueError("another version")
        for row in data["machines"].values():
            checked_record(row)
        for row in data["retired_records"]:
            if type(checked_record(row)["name"]) is not str:
                raise ValueError("a retired record without a name")
        if not all(isinstance(found, list) for found in data["epochs"].values()):
            raise ValueError("epochs of another shape")
        return data
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError) as error:
        raise ClaimStoreError(f"{NAME} cannot be read: {type(error).__name__}") from error


def save(state, data):
    try:
        store.write(store.folder(state), NAME, data)
    except OSError as error:
        raise ClaimStoreError(f"{NAME} cannot be written: {type(error).__name__}") from error


# claims

def register(state, machine: str, token_sha256: str,
             report: Report | Legacy) -> Literal["new", "new epoch", "replay", "stale", "revoked"]:
    with admission(state):
        row = store.machines(state).get(machine)
        if row is None or row.token_sha256 != token_sha256:
            return "revoked"
        data = load(state)
        record = data["machines"].get(machine)
        rejoined = record is not None and record["token_sha256"] != token_sha256
        if rejoined:
            data["retired_records"].append({**data["machines"].pop(machine), "name": machine})
        fresh = rejoined or record is None
        if fresh:
            record = {"token_sha256": token_sha256, "epoch": None, "seq": None, "begun": {}, "legacy": []}
        answer, changed = accept(data["epochs"].get(machine, []), record, report)
        if changed or fresh:
            data["machines"][machine] = record
            if isinstance(report, Report) and report.epoch not in data["epochs"].get(machine, []):
                data["epochs"].setdefault(machine, []).append(report.epoch)
            save(state, data)
        return answer


def accept(epochs, record, report):
    """Apply `report` to `record`: the answer, and whether the record changed."""
    if isinstance(report, Legacy):
        legacy = sorted(report.begun)
        changed = record["legacy"] != legacy
        record["legacy"] = legacy
        return "new", changed
    if report.epoch in epochs[:-1]:
        return "stale", False
    if report.epoch == record["epoch"]:
        if report.seq <= record["seq"]:
            return ("replay" if report.seq == record["seq"] else "stale"), False
    record.update(epoch=report.epoch, seq=report.seq, begun=dict(report.begun), legacy=[])
    return ("new epoch" if epochs and report.epoch != epochs[-1] else "new"), True


def recorded(state, machine: str) -> Recorded | None:
    row = load(state)["machines"].get(machine)
    if row is None:
        return None
    return Recorded(row["epoch"], row["seq"], tuple(sorted(row["begun"].items())), frozenset(row["legacy"]), row["token_sha256"])


def current_epoch(state, machine: str) -> str | None:
    found = recorded(state, machine)
    return None if found is None else found.epoch


def keyed(data):
    """Every record with its holder key."""
    yield from data["machines"].items()
    for row in data["retired_records"]:
        yield row["name"] + REVOKED, row


def holders(state, reference: str) -> dict[str, int | None]:
    """Who has begun `reference`: the reported offset, None for a legacy report. Several retired records of one name
    answer the strictest: None, else the largest offset."""
    found = {}
    for key, row in keyed(load(state)):
        if reference not in row["begun"] and reference not in row["legacy"]:
            continue
        offset = row["begun"].get(reference)
        if key in found:
            offset = None if offset is None or found[key] is None else max(offset, found[key])
        found[key] = offset
    return found


def release(state, reference: str, key: str) -> None:
    """Drop `reference` from the holder `key`, as `holders` names it."""
    with admission(state):
        data = load(state)
        changed = False
        for name, row in keyed(data):
            if name == key and (reference in row["begun"] or reference in row["legacy"]):
                row["begun"].pop(reference, None)
                row["legacy"] = [ref for ref in row["legacy"] if ref != reference]
                changed = True
        if changed:
            data["retired_records"] = [row for row in data["retired_records"] if row["begun"] or row["legacy"]]
            save(state, data)
