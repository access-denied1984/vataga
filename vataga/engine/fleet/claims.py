"""The hub's durable claims of authenticated runner reports (C1-C3).

`<state>/fleet/claims.json` keeps, per machine, what its last accepted report said it has begun. It is written
atomically while `admission` is held; readers take no lock. A file that cannot be read, or has another version or
shape, raises `ClaimStoreError`: it is never read as empty.

`released` maps a machine to the references the owner moved away from it (C15): its claim of one is ignored (no adoption, no
conflict, no hold on a grant) until a report of that machine no longer holds it, which clears the mark.

A record keeps its runner epoch and, in `retired`, the last `RETIRED` epochs before it. A record made under a token
the machine no longer has moves to `retired_records` and keeps holding what it held; its epochs pass to the new record.

Lock order: the poll lock of one machine, then `admission`, then `store.locked`.
"""
import contextlib
import fcntl
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import ContextManager, Literal

from .. import refs
from ..journal import Journal
from . import begun, replica, store

NAME = "claims.json"
VERSION = 1
RETIRED = 16                    # retired epochs kept per machine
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
    seq: int                    # 0 until a sequenced report
    begun: tuple[tuple[str, int], ...]
    legacy: frozenset[str]
    token_sha256: str


@dataclass(frozen=True)
class ClaimSnapshot:
    """A machine's claims as `channel.claims` reads them (C5): `proven` and `unverified` split the references of `begun`."""
    epoch: str | None
    seq: int
    begun: tuple[tuple[str, int], ...]
    proven: frozenset[str]
    unverified: frozenset[str]
    legacy: frozenset[str]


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

def strings(value):
    return isinstance(value, list) and all(type(item) is str for item in value)


def check_claims(row):
    """Raise unless `row` has the token and the claims every record has."""
    if not (type(row["token_sha256"]) is str and isinstance(row["begun"], dict)
            and all(type(at) is int for at in row["begun"].values()) and strings(row["legacy"])):
        raise ValueError("a record of another shape")


def check_machine(row):
    check_claims(row)
    if not ((row["epoch"] is None or type(row["epoch"]) is str) and type(row["seq"]) is int and strings(row["retired"])
            and type(row["at"]) is str):
        raise ValueError("a machine record of another shape")


def load(state):
    try:
        data = store.read(store.folder(state), NAME, None)
        if data is None:
            return {"version": VERSION, "machines": {}, "retired_records": [], "released": {}}
        if data["version"] != VERSION:
            raise ValueError("another version")
        data.setdefault("released", {})
        if not (isinstance(data["released"], dict) and all(strings(refs_) for refs_ in data["released"].values())):
            raise ValueError("released of another shape")
        for row in data["machines"].values():
            check_machine(row)
        for row in data["retired_records"]:
            check_claims(row)
            if type(row["machine"]) is not str:
                raise ValueError("a retired record without a machine")
        return data
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError) as error:
        raise ClaimStoreError(f"{NAME} cannot be read: {type(error).__name__}") from error


def save(state, data):
    try:
        store.write(store.folder(state), NAME, {key: value for key, value in data.items() if key != "released" or value})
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
        fresh = record is None or record["token_sha256"] != token_sha256
        if fresh:
            record = new_record(data, machine, token_sha256, record)
        answer, changed = accept(record, report)
        if answer == "new epoch":
            # F12 (#822): the runner's state was lost; its old replica is moved aside here, under the same admission
            # and before the record is saved, so a move that fails or a crash leaves the next poll to redo it.
            replica.set_aside(state, machine, "new-epoch")
        cleared = unmark(data, machine, record) if changed else False
        if changed or fresh or cleared:
            record["at"] = store.now_text()
            data["machines"][machine] = record
            save(state, data)
        return answer


def unmark(data, machine, record) -> bool:
    """Clear the `released` marks of `machine` for the references its record no longer holds."""
    marked = data["released"].get(machine, [])
    kept = [ref for ref in marked if ref in record["begun"] or ref in record["legacy"]]
    if kept == marked:
        return False
    data["released"][machine] = kept
    if not kept:
        del data["released"][machine]
    return True


def released(state, machine: str) -> frozenset[str]:
    """The references moved away from `machine` whose claim it still reports."""
    return frozenset(load(state)["released"].get(machine, []))


def new_record(data, machine, token_sha256, old):
    """A record under `token_sha256` with no claims. An `old` one, made under another token, moves to
    `retired_records`; the new record takes over its epochs, so a retired epoch stays retired."""
    if old is not None:
        data["retired_records"].append({"machine": machine, **{key: old[key] for key in ("token_sha256", "begun", "legacy")}})
    epoch, retired = (None, []) if old is None else (old["epoch"], old["retired"])
    return {"token_sha256": token_sha256, "epoch": epoch, "retired": retired, "seq": 0, "begun": {}, "legacy": []}


def accept(record, report):
    """Apply `report` to `record`: the answer, and whether the record changed."""
    if isinstance(report, Legacy):
        legacy = sorted(report.begun)
        changed = record["legacy"] != legacy
        record["legacy"] = legacy
        return "new", changed
    if report.epoch in record["retired"]:
        return "stale", False
    previous = record["epoch"]
    if report.epoch == previous and report.seq <= record["seq"]:
        return ("replay" if report.seq == record["seq"] else "stale"), False
    answer = "new"
    if previous is not None and report.epoch != previous:
        record["retired"] = [*record["retired"], previous][-RETIRED:]
        answer = "new epoch"
    record.update(epoch=report.epoch, seq=report.seq, begun=dict(report.begun), legacy=[])
    return answer, True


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
        yield row["machine"] + REVOKED, row


def holders(state, reference: str) -> dict[str, int | None]:
    """Who has begun `reference`: the reported offset, None for a legacy report. Several retired records of one name
    answer the strictest: None, else the largest offset."""
    found = {}
    data = load(state)
    for key, row in keyed(data):
        if reference not in row["begun"] and reference not in row["legacy"] or reference in data["released"].get(key, []):
            continue
        offset = row["begun"].get(reference)
        if key in found:
            offset = None if offset is None or found[key] is None else max(offset, found[key])
        found[key] = offset
    return found


def clear_released(state, reference: str, machine: str) -> None:
    """The owner gives `reference` to `machine` again: what it reports of it counts from now on."""
    with admission(state):
        data = load(state)
        if reference in data["released"].get(machine, []):
            data["released"][machine].remove(reference)
            if not data["released"][machine]:
                del data["released"][machine]
            save(state, data)


def release(state, reference: str, key: str) -> None:
    """Drop `reference` from the holder `key`, as `holders` names it. A machine's own key also marks the reference `released`
    for it: a claim it reports again (it was offline, or its report was in flight) is ignored until it reports none."""
    with admission(state):
        data = load(state)
        changed = False
        if not key.endswith(REVOKED) and reference not in data["released"].get(key, []):
            data["released"].setdefault(key, []).append(reference)
            changed = True
        for name, row in keyed(data):
            if name == key and (reference in row["begun"] or reference in row["legacy"]):
                row["begun"].pop(reference, None)
                row["legacy"] = [ref for ref in row["legacy"] if ref != reference]
                changed = True
        if changed:
            data["retired_records"] = [row for row in data["retired_records"] if row["begun"] or row["legacy"]]
            save(state, data)


# proof against the replica

def begun_state(daemon, state, machine: str, reference: str,
                offset: int) -> Literal["begun", "terminal", "incomplete", "invalid"]:
    """What the replica of `machine` shows of the claim that `reference` had begun at `offset`."""
    repository = reference.rpartition("#")[0]
    engine = daemon.engine(repository) if repository in daemon.served() else None
    if engine is None:
        return "invalid"
    try:
        ref = refs.parse(engine.loaded, reference)
    except ValueError:
        return "invalid"
    try:
        data = Journal(repository, ref.name(), replica.root_of(state, machine)).path.read_bytes()
        if offset <= 0 or data[offset - 1:offset] != b"\n":
            return "incomplete"
        return "terminal" if begun.begun_end(engine, ref, data) is None else "begun"
    except (ValueError, OSError, UnicodeError, TypeError):     # TypeError: an entry's value of a wrong type
        return "incomplete"
