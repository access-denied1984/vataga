"""The write ledger of a repository (C10, C11, T10): which outside writes were admitted, how they ended, what they block.

`<state>/writes/<sha1(repository)[:16]>.jsonl`: append-only JSON lines under `fcntl.flock` on the file, the first
`{"repository": r}`. Records: `grant` and `legacy` (`op`, `reference`), `settle` (`id`, `outcome`, `result`, `by`),
`fence` (`reference`, `generation`), `handed_over` (`to`; null: the writer is here again); each with `at`. State is rebuilt from the file on every call,
and a call returns only after what it appended is on disk.

An operation is open from its grant line until it is settled: it counts as possibly sent. A last line cut short is
ignored (and dropped by the next append); any other line that cannot be read is `LedgerError`, and `admit` then holds
everything.
"""
import fcntl
import hashlib
import json
import os
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from ..journal import state_root
from .scopes import Op, overlaps

MOVED = "writer moved to "        # a refusal that begins so is asked again: the next call goes to the new writer


@dataclass(frozen=True)
class Granted:
    id: str


@dataclass(frozen=True)
class Done:
    id: str
    result: object          # JSON, as `settle` recorded it


@dataclass(frozen=True)
class Held:
    reason: str
    blocking: tuple[str, ...]


@dataclass(frozen=True)
class Refused:
    reason: str


@dataclass(frozen=True)
class OpenOp:
    op: Op
    reference: str | None
    at: str
    legacy: bool


class LedgerError(Exception):
    """A line of the ledger cannot be read: what was admitted is not known."""


class _Ledger:
    """The state the file's lines give, and the append to it; lives as long as the lock."""

    def __init__(self, fd, path, repository):
        self.fd, self.path, self.repository = fd, path, repository
        self.ops = {}           # id -> Op, as last granted
        self.open = {}          # id -> OpenOp, in the order of the grants
        self.done = {}          # id -> the recorded result
        self.fences = {}        # reference -> generation
        self.moved_to = None
        data = os.pread(fd, os.fstat(fd).st_size, 0)
        self.size = data.rfind(b"\n") + 1       # what follows was cut short
        self.torn = len(data) > self.size
        for number, line in enumerate(data[:self.size].split(b"\n")[:-1]):
            try:
                self._take(number, json.loads(line.decode("utf-8")))
            except (ValueError, KeyError, TypeError, AttributeError) as error:
                raise LedgerError(f"{path}: line {number + 1} cannot be read") from error

    def _take(self, number, record):
        if number == 0:
            if record != {"repository": self.repository}:
                raise ValueError("not this repository's header")
            return
        kind = record["t"]
        if kind in ("grant", "legacy"):
            fields = record["op"]
            op = Op(**{**fields, "scopes": tuple(fields["scopes"]), "generation": tuple(fields["generation"])})
            self.ops[op.id] = op
            self.done.pop(op.id, None)
            self.open[op.id] = OpenOp(op, record["reference"], record["at"], kind == "legacy")
        elif kind == "settle":
            id, outcome = record["id"], record["outcome"]
            if outcome not in ("done", "failed"):
                raise ValueError("unknown outcome")
            self.open.pop(id, None)
            if outcome == "done":
                self.done[id] = record["result"]
        elif kind == "fence":
            self.fences[record["reference"]] = tuple(record["generation"])
        elif kind == "handed_over":
            self.moved_to = record["to"]
        else:
            raise ValueError("unknown record")

    def append(self, record):
        record = {**record, "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        if self.torn:
            os.ftruncate(self.fd, self.size)
            self.torn = False
        first = not self.size
        lines = ([{"repository": self.repository}] if first else []) + [record]
        data = "".join(json.dumps(line) + "\n" for line in lines).encode()
        left = memoryview(data)
        while left:
            left = left[os.write(self.fd, left):]
        os.fsync(self.fd)
        if first:           # a new file is durable only with its directory entries
            for folder in (self.path.parent, self.path.parent.parent):
                _sync_folder(folder)
        self.size += len(data)

    def raise_fence(self, reference, generation):
        if reference in self.fences and generation <= self.fences[reference]:
            return
        self.append({"t": "fence", "reference": reference, "generation": list(generation)})
        self.fences[reference] = generation


def _sync_folder(folder):
    fd = os.open(folder, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


@contextmanager
def _locked(state, repository, create=False):
    """The repository's ledger under its file's lock; None when there is no file and `create` is not asked."""
    root = Path(state) if state is not None else state_root()
    path = root / "writes" / f"{hashlib.sha1(repository.encode()).hexdigest()[:16]}.jsonl"
    if create:
        path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_RDWR | os.O_APPEND | (os.O_CREAT if create else 0), 0o644)
    except FileNotFoundError:
        if create:
            raise
        yield None
        return
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield _Ledger(fd, path, repository)
    finally:
        os.close(fd)


def admit(state, op: Op, reference: str | None) -> Granted | Done | Held | Refused:
    """Whether the write `op` of `reference` may be sent now (C11). `Granted` is on disk before it is answered."""
    try:
        with _locked(state, op.repository, create=True) as ledger:
            return _admit(ledger, op, reference)
    except LedgerError:
        return Held("ledger unreadable", ())


def _admit(ledger, op, reference):
    if ledger.moved_to is not None:
        return Refused(f"{MOVED}{ledger.moved_to}")
    record = {"op": asdict(op), "reference": reference}
    if op.port == "run":        # a legacy write is under way whatever is answered: recorded, never held back
        ledger.append({"t": "legacy", **record})
        return Granted(op.id)
    if reference is not None:
        fence = ledger.fences.get(reference)
        if fence is not None and op.generation < fence:
            return Refused(f"superseded by {fence}")
        ledger.raise_fence(reference, op.generation)
    known = ledger.ops.get(op.id)
    # an id that settled `failed` wrote nothing: it may come back with other arguments (a merge at the new head)
    if (op.id in ledger.open or op.id in ledger.done) and known.digest != op.digest:
        return Refused("operation id reused with other content")
    if op.id in ledger.done:
        return Done(op.id, ledger.done[op.id])
    if op.id in ledger.open:
        return Held(f"outcome of {op.id} unknown", (op.id,))
    blocking = [found for found in ledger.open.values() if overlaps(found.op.scopes, op.scopes)]
    if blocking:
        first = blocking[0]
        return Held(f"{first.op.method} of {first.reference or 'no task'} ({first.op.id}) is open",
                    tuple(found.op.id for found in blocking))
    ledger.append({"t": "grant", **record})
    return Granted(op.id)


def settle(state, repository, id, outcome: Literal["done", "failed"], result=None,
           by: Literal["call", "verify"] = "call") -> bool:
    """Record how the open operation `id` ended; False when it is not open."""
    with _locked(state, repository) as ledger:
        if ledger is None or id not in ledger.open:
            return False
        ledger.append({"t": "settle", "id": id, "outcome": outcome, "result": result, "by": by})
        return True


def fence(state, repository, reference, generation) -> None:
    """Refuse from now on the writes of `reference` below `generation`; a lower fence than the recorded one is ignored."""
    with _locked(state, repository, create=True) as ledger:
        ledger.raise_fence(reference, tuple(generation))


def open_ops(state, repository) -> list[OpenOp]:
    """The operations granted and not settled, in the order of their grants."""
    with _locked(state, repository) as ledger:
        return [] if ledger is None else list(ledger.open.values())


def hand_over(state, repository, to: str) -> Literal["handed", "open ops", "already"]:
    """Move the writer to the machine `to`; nothing is admitted here from then on. The check for open operations and the
    record are one step under the lock: an operation is granted before it (and nothing is handed) or refused after."""
    with _locked(state, repository, create=True) as ledger:
        if ledger.moved_to == to:
            return "already"
        if ledger.open:
            return "open ops"
        ledger.append({"t": "handed_over", "to": to})
        return "handed"


def take_over(state, repository) -> None:
    """The writer is this machine again: a ledger handed over earlier admits from now on."""
    with _locked(state, repository) as ledger:
        if ledger is not None and ledger.moved_to is not None:
            ledger.append({"t": "handed_over", "to": None})


def handed_over(state, repository) -> str | None:
    """The machine the repository's writer moved to; None while it is here."""
    with _locked(state, repository) as ledger:
        return None if ledger is None else ledger.moved_to
