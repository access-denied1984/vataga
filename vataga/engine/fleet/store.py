"""The hub's store (C4): machines, leases, the term, join codes, commands and their results.

Files under `<state>/fleet/`, one JSON file per kind, each written atomically (a temporary file in the same folder,
then `os.replace`) while `<state>/fleet/.lock` is held with `fcntl.flock`. A crash leaves the old file whole.

A join token is never stored: a machine row keeps its sha256, and `by_token` compares hashes in constant time.
Every public function takes `state` first and takes the lock itself; none calls another public one inside the lock
(flock on two descriptors of one process would wait on itself).
"""
import contextlib
import fcntl
import hashlib
import hmac
import json
import os
import secrets
import tempfile
import uuid
from dataclasses import asdict, dataclass, field, fields, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

FOLDER = "fleet"
IDENTITY = frozenset({"name", "token_sha256", "joined_at", "hub"})       # what a touch of a machine row never changes


@dataclass(frozen=True)
class Machine:
    name: str
    token_sha256: str
    joined_at: str
    last_seen: str | None
    hub: bool = False
    version: str = ""
    commit: str = ""
    api_url: str = ""
    listen_url: str = ""
    slots_free: int = 0
    slots_total: int = 0
    capabilities: dict = field(default_factory=dict)
    poll_sent_at: str | None = None
    running: dict = field(default_factory=dict)      # {account: runs in flight} of the latest poll
    ahead: dict = field(default_factory=dict)        # {reference: {"count", "at"}}: commits not on the remote (C15)


@dataclass(frozen=True)
class Lease:
    reference: str
    machine: str
    term: tuple[int, str]
    since: str
    renewed: str
    releasing: str | None = None
    id: str = ""                    # "" and seq 0: a row written before leases carried them
    seq: int = 0


@dataclass(frozen=True)
class Command:
    id: str
    machine: str
    kind: str
    args: dict
    at: str


@dataclass(frozen=True)
class Result:
    id: str
    outcome: str
    detail: dict
    at: str


class LeaseTaken(Exception):
    """The reference is leased to another machine."""

    def __init__(self, reference, holder):
        super().__init__(f"{reference} is leased to {holder}")
        self.reference = reference
        self.holder = holder


def folder(state):
    return Path(state) / FOLDER


@contextlib.contextmanager
def locked(state):
    root = folder(state)
    root.mkdir(parents=True, exist_ok=True)
    with open(root / ".lock", "a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield root


def read(root, name, default):
    try:
        return json.loads((root / name).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


def write(root, name, data):
    """Replace `<root>/<name>` whole: the old file stays when anything fails before the `os.replace`."""
    handle, temp = tempfile.mkstemp(dir=root, prefix=f".{name}.")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            json.dump(data, out, sort_keys=True)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temp, root / name)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(temp)
        raise


def now_text():
    return datetime.now(timezone.utc).isoformat()


def make(kind, row):
    known = {item.name for item in fields(kind)}
    return kind(**{key: value for key, value in row.items() if key in known})


def lease_of(row):
    return make(Lease, {**row, "term": tuple(row["term"])})


def lease_row(lease):
    return {**asdict(lease), "term": list(lease.term)}


# machines

def machines(state) -> dict[str, Machine]:
    with locked(state) as root:
        return {name: make(Machine, row) for name, row in read(root, "machines.json", {}).items()}


def save_machine(state, machine: Machine) -> None:
    with locked(state) as root:
        rows = read(root, "machines.json", {})
        rows[machine.name] = asdict(machine)
        write(root, "machines.json", rows)


def touch_machine(state, name: str, token_sha256: str, changes: dict) -> Machine | None:
    """Apply `changes` to the row read under the lock; None, writing nothing, when it is gone or holds another token."""
    refused = set(changes) - ({item.name for item in fields(Machine)} - IDENTITY)
    if refused:
        raise ValueError(f"a touch cannot change {', '.join(sorted(refused))}")
    with locked(state) as root:
        rows = read(root, "machines.json", {})
        row = rows.get(name)
        if row is None or row["token_sha256"] != token_sha256:
            return None
        machine = replace(make(Machine, row), **changes)
        rows[name] = asdict(machine)
        write(root, "machines.json", rows)
        return machine


def remove_machine(state, name: str) -> bool:
    """Revoke a machine and drop its pending commands: a later machine of this name never receives them."""
    with locked(state) as root:
        rows = read(root, "machines.json", {})
        if name not in rows:
            return False
        commands = read(root, "commands.json", [])
        left = [row for row in commands if row["machine"] != name]
        if len(left) != len(commands):
            write(root, "commands.json", left)       # first: a crash between the writes leaves the row to revoke again
        del rows[name]
        write(root, "machines.json", rows)
        return True


def by_token(state, token: str) -> Machine | None:
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    found = None
    for machine in machines(state).values():
        if hmac.compare_digest(machine.token_sha256, digest):
            found = machine
    return found


# leases

def leases(state) -> dict[str, Lease]:
    with locked(state) as root:
        return {reference: lease_of(row) for reference, row in read(root, "leases.json", {}).items()}


def grant(state, reference, machine, term) -> Lease:
    with locked(state) as root:
        rows = read(root, "leases.json", {})
        held = rows.get(reference)
        if held is not None:
            if held["machine"] != machine:
                raise LeaseTaken(reference, held["machine"])
            return lease_of(held)
        seq = take_seq(root)
        at = now_text()
        lease = Lease(reference, machine, tuple(term), at, at, id=uuid.uuid4().hex, seq=seq)
        rows[reference] = lease_row(lease)
        write(root, "leases.json", rows)
        return lease


def take_seq(root) -> int:
    """The next number of a grant, under the store's lock: it lives outside the core's store, so it rises across a lost one."""
    seq = read(root, "lease-seq.json", {"next": 1})["next"]
    write(root, "lease-seq.json", {"next": seq + 1})       # first: a crash leaves a gap, never a number used twice
    return seq


def next_seq(state) -> int:
    with locked(state) as root:
        return take_seq(root)


def renew(state, machine, references, at) -> None:
    with locked(state) as root:
        rows = read(root, "leases.json", {})
        changed = False
        for reference in references:
            row = rows.get(reference)
            if row is not None and row["machine"] == machine:
                row["renewed"] = at
                changed = True
        if changed:
            write(root, "leases.json", rows)


def set_lease(state, lease: Lease) -> None:
    with locked(state) as root:
        rows = read(root, "leases.json", {})
        rows[lease.reference] = lease_row(lease)
        write(root, "leases.json", rows)


def generation(lease: Lease | None) -> tuple[int, str, int]:
    """Which grant this is: the hub's term and the lease's number; `(0, "", 0)` for no lease."""
    return (0, "", 0) if lease is None else (*lease.term, lease.seq)


def drop_lease(state, reference, holder: str | None = None) -> Lease | None:
    """Drop the lease; with `holder`, only when that machine holds it."""
    with locked(state) as root:
        rows = read(root, "leases.json", {})
        row = rows.get(reference)
        if row is None or holder is not None and row["machine"] != holder:
            return None
        del rows[reference]
        write(root, "leases.json", rows)
        return lease_of(row)


# term

def term(state) -> tuple[int, str] | None:
    with locked(state) as root:
        row = read(root, "term.json", None)
    return None if row is None else (row["number"], row["name"])


def set_term(state, number: int, name: str, hub_url: str) -> None:
    with locked(state) as root:
        write(root, "term.json", {"number": number, "name": name, "hub_url": hub_url})


# join codes: only the sha256 of a code is kept

def code_key(code):
    return hashlib.sha256(code.encode("utf-8")).hexdigest()


def stamp(moment):
    return moment.isoformat()


def make_code(state, ttl: int, now) -> str:
    code = secrets.token_urlsafe(16)
    with locked(state) as root:
        rows = read(root, "codes.json", {})
        rows = {key: expires for key, expires in rows.items() if datetime.fromisoformat(expires) > now}
        rows[code_key(code)] = stamp(now + timedelta(seconds=ttl))
        write(root, "codes.json", rows)
    return code


def use_code(state, code: str, now) -> bool:
    key = code_key(code)
    with locked(state) as root:
        rows = read(root, "codes.json", {})
        expires = rows.pop(key, None)
        if expires is None:
            return False
        write(root, "codes.json", rows)       # used or expired, the code is gone either way
        return datetime.fromisoformat(expires) > now


# commands and results

def enqueue(state, machine, kind, args) -> Command:
    command = Command(uuid.uuid4().hex, machine, kind, args, now_text())
    with locked(state) as root:
        rows = read(root, "commands.json", [])
        rows.append(asdict(command))
        write(root, "commands.json", rows)
    from . import channel       # channel imports this module
    channel.notify(machine)
    return command


def pending(state, machine) -> list[Command]:
    with locked(state) as root:
        rows = read(root, "commands.json", [])
        done = read(root, "results.json", [])
    answered = {row["id"] for row in done}
    return [make(Command, row) for row in rows if row["machine"] == machine and row["id"] not in answered]


def record_result(state, result: Result, keep: int) -> Result:
    with locked(state) as root:
        rows = read(root, "results.json", [])
        for row in rows:
            if row["id"] == result.id:
                return make(Result, row)
        rows.append(asdict(result))
        write(root, "results.json", rows[-keep:])
        commands = read(root, "commands.json", [])
        left = [row for row in commands if row["id"] != result.id]
        if len(left) != len(commands):
            write(root, "commands.json", left)
    from . import channel       # channel imports this module
    channel.answered()
    return result


def withdraw(state, id, keep: int) -> Result | None:
    """Stop waiting for a command: a machine that has not taken it never does. The last `keep` of them are remembered,
    for one the machine took may still be answered (`take_withdrawn`). A result already there is returned instead."""
    with locked(state) as root:
        for row in read(root, "results.json", []):
            if row["id"] == id:
                return make(Result, row)
        rows = read(root, "commands.json", [])
        left = [row for row in rows if row["id"] != id]
        if len(left) != len(rows):
            gone = read(root, "withdrawn.json", []) + [row for row in rows if row["id"] == id]
            write(root, "withdrawn.json", gone[-keep:])     # first: a crash leaves it waiting, never forgotten
            write(root, "commands.json", left)
    return None


def withdrawn(state, machine) -> set[str]:
    """The ids of the withdrawn commands of `machine` not answered yet."""
    with locked(state) as root:
        return {row["id"] for row in read(root, "withdrawn.json", []) if row["machine"] == machine}


def take_withdrawn(state, machine, id) -> Command | None:
    """The withdrawn command `id` of `machine`, forgotten: its late result is acted on once."""
    with locked(state) as root:
        rows = read(root, "withdrawn.json", [])
        for row in rows:
            if row["id"] == id and row["machine"] == machine:
                write(root, "withdrawn.json", [other for other in rows if other is not row])
                return make(Command, row)
    return None


def command_state(state, id) -> tuple[bool, Result | None]:
    """Whether the command `id` waits, and its result once there is one, read in one step."""
    with locked(state) as root:
        commands, results = read(root, "commands.json", []), read(root, "results.json", [])
    return (any(row["id"] == id for row in commands),
            next((make(Result, row) for row in results if row["id"] == id), None))


def result_of(state, id) -> Result | None:
    with locked(state) as root:
        for row in read(root, "results.json", []):
            if row["id"] == id:
                return make(Result, row)
    return None
