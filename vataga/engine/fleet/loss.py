"""Holds before a runner is lost or moved (W8): no loss transition becomes effective until every writer that may be
affected has durably acknowledged a repository hold (`writes/ledger.hold`).

`secure(server, machine, kind, transition)` runs a loss transition (a revocation, a lease removal, a reassignment) in
three steps, so that no lock is held across a wait on another machine:

1. Under the machine's poll lock and `claims.admission` (that order): derive every isolation-required repository the
   machine may affect, from the persisted settings, the machine's leases and every claim ever recorded for it, never
   from a report that may be missing or late. Persist the incident and its admission barrier (`incidents.json`: while
   an incident is open no lease is granted to the machine, `blocked`).
2. With no lock held: install the hold at each repository's writer, the hub's own ledger directly, another machine by
   the `hold` command. Each acknowledgement is kept on disk (`acks`), so a crash or a retry resumes and a hold is never
   installed twice (the ledger answers `already`).
3. Under the same locks again: validate the incident, the permissions (they may have grown), each acknowledgement
   against the writer the table names now, and the handoffs pending; only then run `transition` and close the incident.

Anything else is a refusal with a reason and the transition is not run; calling again resumes. A hold is never released
here: only the authoritative reconciliation (`reconcile`) releases one. A hold carries no token and nothing here writes one.
"""
from dataclasses import dataclass
from typing import Any, Callable
import uuid

from .. import isolation, settings
from ..settings import SettingsError
from ..writes import ledger as write_ledger
from . import channel, claims, placement, store, writers

NAME = "incidents.json"
UNREPORTED = "unreported"       # the epoch of a machine that never sent a sequenced report
UNREADABLE = (claims.ClaimStoreError, OSError, ValueError, KeyError, TypeError, write_ledger.LedgerError)


@dataclass(frozen=True)
class Outcome:
    """`done` when the transition ran, with its `value`; else `reason` says what is not acknowledged yet."""
    done: bool
    reason: str = ""
    value: Any = None


# the incidents

def _read(root):
    rows = store.read(root, NAME, {})
    if not isinstance(rows, dict):
        raise claims.ClaimStoreError(f"{NAME} cannot be read")
    return rows


def incidents(state) -> dict[str, dict]:
    try:
        with store.locked(state) as root:
            return _read(root)
    except (OSError, ValueError) as error:
        raise claims.ClaimStoreError(f"{NAME} cannot be read: {type(error).__name__}") from error


def _update(state, id, change: Callable[[dict], None]) -> dict:
    with store.locked(state) as root:
        rows = _read(root)
        change(rows[id])
        store.write(root, NAME, rows)
        return rows[id]


def blocked(state, machine: str) -> str | None:
    """The admission barrier: the id of the open incident of `machine`, to which no lease is granted. A file that cannot
    be read raises `ClaimStoreError`, so nothing is granted on it."""
    return next((id for id, row in sorted(incidents(state).items()) if row["machine"] == machine and row["state"] == "open"), None)


# what a loss reaches

def _layer(loaded, repository):
    try:
        return settings.load(repository, machine_file=loaded.files[settings.MACHINE], shipped=loaded.shipped, others_stop=True)
    except (SettingsError, KeyError, OSError, ValueError):
        return None


def affected(state, loaded, machine: str, hub_name: str) -> list[str]:
    """Every repository the loss of `machine` may reach that needs the isolation boundary. Conservative: a repository whose
    settings cannot be read, or that is no longer configured, counts as isolation-required; the fallback `all` counts
    every required repository; leases and recorded claims count whatever the settings say now."""
    configured = set(loaded.names("repositories"))
    found, candidates = set(), set()
    fallback_all = loaded.value("hub.fallback") == "all"
    for repository in configured:
        layer = _layer(loaded, repository)
        if layer is None or isolation.required(layer, repository) and (fallback_all or machine in placement.may(layer, hub_name, repository)):
            found.add(repository)
    for reference, lease in store.leases(state).items():
        if lease.machine == machine:
            candidates.add(reference.rpartition("#")[0])
    for key, row in claims.keyed(claims.load(state)):
        if key in (machine, machine + claims.REVOKED):
            candidates.update(reference.rpartition("#")[0] for reference in (*row["begun"], *row["legacy"]))
    for repository in candidates:
        layer = _layer(loaded, repository) if repository in configured else None
        if layer is None or isolation.required(layer, repository):
            found.add(repository)
    return sorted(found)


def _writer(state, loaded, repository, hub_name):
    layer = _layer(loaded, repository)
    if layer is None:
        return writers.table(state).get(repository) or hub_name
    return writers.writer_of(state, layer, repository, hub_name)


def _open(server, machine, kind, hub_name) -> str | None:
    """Step 1, under the locks: the open incident of `machine`, made or widened to cover what is affected now; None when
    nothing is affected and no incident is open."""
    state = server.state
    wanted = affected(state, server.loaded, machine, hub_name)
    with store.locked(state) as root:
        rows = _read(root)
        id = next((id for id, row in sorted(rows.items()) if row["machine"] == machine and row["state"] == "open"), None)
        if id is None:
            if not wanted:
                return None
            id = "loss-" + uuid.uuid4().hex
            epoch = claims.current_epoch(state, machine) or UNREPORTED
            rows[id] = {"machine": machine, "kind": kind, "epoch": epoch, "state": "open", "at": store.now_text(),
                        "repositories": [], "acks": {}}
        row = rows[id]
        grown = [repository for repository in wanted if repository not in row["repositories"]]
        if grown:
            row["repositories"] = sorted([*row["repositories"], *grown])
        store.write(root, NAME, rows)
    return id


# step 2: the holds

def _agrees(body, writer, incident, machine, epoch) -> bool:
    return (isinstance(body, dict) and body.get("result") in ("held", "already") and body.get("writer") == writer
            and (body.get("incident"), body.get("runner"), body.get("epoch")) == (incident, machine, epoch)
            and isinstance(body.get("open"), list) and all(isinstance(id, str) for id in body["open"]))


def _install_one(server, id, repository, hub_name) -> str | None:
    """None once the hold is acknowledged by the writer the table names now, else why not."""
    state = server.state
    row = incidents(state)[id]
    machine, epoch = row["machine"], row["epoch"]
    writer = _writer(state, server.loaded, repository, hub_name)
    ack = row["acks"].get(repository)
    if ack is None or ack["writer"] != writer:      # a writer that changed: nothing acknowledged by the old one counts
        ack = {"writer": writer, "command": None, "acked": False}
        _update(state, id, lambda one: one["acks"].__setitem__(repository, ack))
    if ack["acked"]:
        return None

    def keep(**changes):
        ack.update(changes)
        _update(state, id, lambda one: one["acks"].__setitem__(repository, dict(ack)))

    if writer == hub_name:
        try:
            held = write_ledger.hold(state, repository, id, machine, epoch)
        except write_ledger.Moved as moved:
            return f"the writer of {repository} moved to {moved.to}"
        keep(acked=True, open=list(held.open))
        return None
    machines = store.machines(state)
    if writer not in machines:
        return f"{writer} is not a joined machine"
    queued, result = (False, None) if ack["command"] is None else store.command_state(state, ack["command"])
    if result is None:
        if ack["command"] is None or not queued:
            if not channel.online(machines[writer], server.loaded):
                return f"writer {writer} is offline"
            args = {"repository": repository, "incident": id, "runner": machine, "epoch": epoch}
            keep(command=store.enqueue(state, writer, "hold", args).id)
        result = channel.await_result(state, ack["command"], server.loaded.value("hub.relay_wait"))     # no lock is held
        if result is None:
            return f"writer {writer} has not acknowledged the hold of {repository}"
    body = result.detail.get("body")
    if result.outcome == "ok" and _agrees(body, writer, id, machine, epoch):
        keep(acked=True, open=list(body["open"]))
        return None
    keep(command=None)      # asked again at the next call: a refusal, or an answer of another hold or writer
    return f"writer {writer} did not acknowledge the hold of {repository}: {result.detail.get('reason') or result.outcome}"


def _install(server, id, hub_name) -> str | None:
    for repository in incidents(server.state)[id]["repositories"]:
        reason = _install_one(server, id, repository, hub_name)
        if reason is not None:
            return reason
    return None


# step 3: the validation

def _validate(server, id, machine, hub_name) -> str | None:
    """Under the locks: why the transition may not run yet; None when everything it depends on still holds."""
    state = server.state
    row = incidents(state).get(id)
    if row is None or row["state"] != "open" or row["machine"] != machine:
        return f"the incident {id} is not open"
    if machine not in store.machines(state):
        return f"{machine} is not a joined machine"
    grown = [repository for repository in affected(state, server.loaded, machine, hub_name) if repository not in row["repositories"]]
    if grown:
        _open(server, machine, row["kind"], hub_name)
        return f"the loss reaches {', '.join(grown)} as well: its hold is installed first"
    table, pending = writers.table(state), writers.handoffs(state)
    for repository in row["repositories"]:
        ack = row["acks"].get(repository)
        if ack is None or not ack["acked"]:
            return f"the hold of {repository} is not acknowledged"
        if table.get(repository) != ack["writer"]:
            _update(state, id, lambda one: one["acks"].pop(repository, None))
            return f"the writer of {repository} changed: the hold is installed again"
        if repository in pending:
            return f"the writer of {repository} is being handed over"
        if ack["writer"] == hub_name and not any((held.incident, held.runner, held.epoch) == (id, machine, row["epoch"])
                                                 for held in write_ledger.holds(state, repository)):
            return f"the hold of {repository} is not in its ledger"
    return None


def secure(server, machine: str, kind: str, transition: Callable[[], Any]) -> Outcome:
    """Run `transition` (the loss of `machine`) once every affected writer has acknowledged its hold; see the module.
    `server` has `state` and `loaded`. The transition runs under the machine's poll lock and the admission, and only
    once. Repeating the call after a refusal or a crash resumes the same incident."""
    from ..settings import machine_name
    state, hub_name = server.state, machine_name(server.loaded)
    try:
        with claims.poll_lock(state, machine), claims.admission(state):
            id = _open(server, machine, kind, hub_name)
            if id is None:
                return Outcome(True, value=transition())
        reason = _install(server, id, hub_name)
        if reason is not None:
            return Outcome(False, reason)
        with claims.poll_lock(state, machine), claims.admission(state):
            reason = _validate(server, id, machine, hub_name)
            if reason is not None:
                return Outcome(False, reason)
            # Closed first: a crash after the transition must not leave a barrier for a machine that is gone; a crash before it
            # leaves the machine to be secured again under a new incident, whose holds the ledgers repeat (`already`).
            # `ask` is made after every hold is in place: only a report that echoes it was sampled after them (`reconcile`).
            _update(state, id, lambda one: one.update(state="done", ended=store.now_text(), ask=uuid.uuid4().hex))
            try:
                return Outcome(True, value=transition())
            except BaseException:
                _update(state, id, lambda one: one.update(state="open", ended=None))
                raise
    except UNREADABLE as error:
        return Outcome(False, f"the holds cannot be installed: {type(error).__name__}: {error}")
