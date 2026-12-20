"""Reconciling the holds a loss left (W8): only a complete, ordered report from the original runner replaces a conservative
repository hold (`loss`) with the actual unprotected handles, and those last until that runner confirms them stopped.

The runner reports what it sees itself, never through the hub's replica of its journals, so a replica that lags decides
nothing: each poll of a runner that is asked (`asks`) carries `unprotected`: `{asks, incomplete, handles}`. A handle is
`{reference, handle, generation, stopped}`; `stopped` is true only when the handle's leader has ended and no process of the
user carries its `VATAGA_RUN` token (`writes/legacy.stopped`). Nothing of a token is in a report. `incomplete` names the
repositories whose journals or settings could not be read; their handles are not known.

The hub keeps the newest report accepted for each machine (`reconcile.json`) and uses it for an incident only when all hold:
* the report was accepted as new by `claims.register`, so a stale, replayed or reordered one is never kept;
* its epoch is the epoch the hold was installed for (a runner whose state was lost, or one that never reported, is another
  runner: its hold stays);
* it echoes the incident's `ask`, which the hub made after every hold of the incident was in place and gave the runner in a poll
  answer, so it was sampled after the uncertain interval;
* the hold's repository is not `incomplete`.

Then, with no lock held and from the hub's tick, the hold is reconciled at the repository's writer (`writes/ledger.reconcile`,
by the `reconcile` command for another machine): every handle that is not confirmed stopped is registered as the open legacy
operation `legacy:<ref>:<handle>` and the hold is released, in one step on the ledger. No handle is made up: only reported ones.
A later report of the same runner and epoch that lists a registered handle as stopped has the hub settle its operation `done`
by `call`; until then the operation holds the writes it overlaps. Anything else (an unreadable file, a writer that is offline
or moved, a refusal) leaves the hold in force and is tried again at the next tick.

Locks: the report is kept under the machine's poll lock (before `admission`, before `store.locked`); the tick holds none while
it waits on a writer.
"""
from dataclasses import asdict
import time

from .. import refs
from ..journal import Journal
from ..writes import context, legacy, scopes
from ..writes import ledger as write_ledger
from . import channel, claims, loss, store, writers

NAME = "reconcile.json"
UNREADABLE = loss.UNREADABLE
SETTLE = "settle"       # an ask with no incident: report again while registered handles wait for their confirmation


# the runner's side: what it sees

def sample(daemon, state, asks, now=None):
    """The `unprotected` section of a poll: the legacy handles of every journal under `state`, each with whether it is confirmed
    stopped; a repository that cannot be read is named in `incomplete`. `asks` are echoed: the hub's, received before this."""
    from .. import run
    now = time.time() if now is None else now
    served, handles, incomplete = set(daemon.served()), {}, set()
    for repository, name in Journal.all(state):
        engine = daemon.engine(repository) if repository in served else None
        if engine is None:
            incomplete.add(repository)
            continue
        try:
            ref = refs.of_name(engine.loaded, repository, name)
        except ValueError:      # not the journal of a task
            continue
        try:
            entries = Journal(repository, name, state).read()
            found = legacy.legacy_runs(engine.loaded, repository, entries, run.legacy_homes(engine))
            generation = list(context.generation_of(ref.text()))
            for handle, home, record in found:
                stopped = (home / legacy.SETTLED).exists() or legacy.stopped(home, record, now)
                handles[(ref.text(), handle)] = {"reference": ref.text(), "handle": handle, "generation": generation,
                                                 "stopped": stopped}
        except (OSError, ValueError, UnicodeError, TypeError, AttributeError, KeyError):
            incomplete.add(repository)
    return {"asks": sorted(asks), "incomplete": sorted(incomplete), "handles": [handles[key] for key in sorted(handles)]}


# the hub's file

def _read(root):
    data = store.read(root, NAME, {})
    if not isinstance(data, dict):
        raise claims.ClaimStoreError(f"{NAME} cannot be read")
    return {"reports": data.get("reports") or {}, "registered": data.get("registered") or {}, "pending": data.get("pending") or {}}


def load(state):
    try:
        with store.locked(state) as root:
            return _read(root)
    except (OSError, ValueError, AttributeError) as error:
        raise claims.ClaimStoreError(f"{NAME} cannot be read: {type(error).__name__}") from error


def _change(state, change):
    with store.locked(state) as root:
        data = _read(root)
        change(data)
        store.write(root, NAME, data)


def parsed(given):
    """The `unprotected` section as it is kept, or None when it is not a well formed one."""
    if not isinstance(given, dict):
        return None
    asks, incomplete, handles = given.get("asks"), given.get("incomplete"), given.get("handles")
    if not (isinstance(asks, list) and all(isinstance(one, str) for one in asks)
            and isinstance(incomplete, list) and all(isinstance(one, str) for one in incomplete) and isinstance(handles, list)):
        return None
    rows = []
    for one in handles:
        if not (isinstance(one, dict) and claims.is_reference(one.get("reference")) and isinstance(one.get("handle"), str)
                and one["handle"] and isinstance(one.get("generation"), list) and [type(part) for part in one["generation"]] == [int, str, int]
                and type(one.get("stopped")) is bool):
            return None
        rows.append({name: one[name] for name in ("reference", "handle", "generation", "stopped")})
    return {"asks": asks, "incomplete": incomplete, "handles": rows}


def keep(state, machine, report: claims.Report, given) -> bool:
    """Keep the `unprotected` section of a report that `claims.register` accepted as new (the caller holds the machine's poll
    lock). False when there is none, or it is not well formed: what was kept stays, and only a later report counts."""
    found = parsed(given)
    if found is None:
        return False
    _change(state, lambda data: data["reports"].__setitem__(machine, {"epoch": report.epoch, "seq": report.seq, **found}))
    return True


# what the hub asks of a runner

def _pending(row, writer_of):
    return [repository for repository in row["repositories"] if row.get("released", {}).get(repository) != writer_of(repository)]


def asks(state, loaded, machine) -> list[str]:
    """The `ask` of each closed incident of `machine` that still has a hold to reconcile; the runner echoes them in its report.
    A file that cannot be read asks for everything it can: nothing is released on it."""
    from ..settings import machine_name
    hub_name = machine_name(loaded)
    try:
        found = [row["ask"] for row in loss.incidents(state).values()
                 if row["machine"] == machine and row["state"] == "done" and row.get("ask")
                 and _pending(row, lambda repository: loss._writer(state, loaded, repository, hub_name))]
        # a registered handle is settled only by a later report: the runner keeps sampling until each one is confirmed stopped
        if any(rec["machine"] == machine for rec in load(state)["registered"].values()):
            found.append(SETTLE)
        return sorted(found)
    except (*UNREADABLE, KeyError, TypeError, AttributeError):
        return []


# the tick

def authoritative(report, row, repository) -> bool:
    return (report is not None and row["epoch"] != loss.UNREPORTED and report["epoch"] == row["epoch"]
            and row.get("ask") in report["asks"] and repository not in report["incomplete"])


def op_of(repository, reference, handle, generation):
    return scopes.Op(legacy.op_id(reference, handle), repository, "run", "legacy", (scopes.REPOSITORY,), tuple(generation), "",
                     {"handle": handle})


def _ops(data, report, machine, repository):
    """`[(op, reference)]` to register for `repository`: the reported handles not confirmed stopped, and those already noted for
    this runner and repository whose release was not confirmed (a crash or an answer lost in between)."""
    found = {}
    for one in report["handles"]:
        if one["reference"].rpartition("#")[0] == repository and not one["stopped"]:
            found[legacy.op_id(one["reference"], one["handle"])] = (one["reference"], one["handle"], one["generation"])
    for id, rec in data["registered"].items():
        if (rec["machine"], rec["repository"], rec["confirmed"]) == (machine, repository, False):
            found.setdefault(id, (rec["reference"], rec["handle"], rec["generation"]))
    return [(op_of(repository, reference, handle, generation), reference) for reference, handle, generation in found.values()]


def _note(state, ops, machine, report, incident):
    def change(data):
        for op, reference in ops:
            data["registered"][op.id] = {"repository": op.repository, "machine": machine, "epoch": report["epoch"], "seq": report["seq"],
                                         "reference": reference, "handle": op.detail["handle"], "generation": list(op.generation),
                                         "incident": incident, "confirmed": False}
    _change(state, change)


def _confirm(state, id, repository, writer):
    """The release is acknowledged by `writer`: the operations noted for it stand registered, and the incident says so."""
    def change(data):
        for rec in data["registered"].values():
            if rec["incident"] == id and rec["repository"] == repository:
                rec["confirmed"] = True
        data["pending"].pop(f"{id}|{repository}", None)
    _change(state, change)
    loss._update(state, id, lambda row: row.setdefault("released", {}).__setitem__(repository, writer))


def _args(id, row, repository, ops):
    return {"repository": repository, "incident": id, "runner": row["machine"], "epoch": row["epoch"],
            "ops": [{"op": asdict(op), "reference": reference} for op, reference in ops]}


def _agrees(body, writer, id, row) -> bool:
    return (isinstance(body, dict) and body.get("result") in ("released", "not held") and body.get("writer") == writer
            and (body.get("incident"), body.get("runner"), body.get("epoch")) == (id, row["machine"], row["epoch"]))


def moved(state, loaded, hub_name, machine, reference) -> None:
    """The owner moves `reference` away from `machine` (C15): the handles its last kept report shows unprotected for it are
    registered, as in a reconciliation, as open legacy operations at the repository's writer, so that they hold the overlapping
    writes of the new holder until `_settle` sees the old machine confirm them stopped. A report of an earlier ask is all there is
    to go on: with none, or none unprotected, nothing is registered. Raises what the ledger raises; the caller holds `admission`."""
    report = load(state)["reports"].get(machine)
    repository = reference.rpartition("#")[0]
    ops = [] if report is None else [(op_of(repository, one["reference"], one["handle"], one["generation"]), reference)
                                     for one in report["handles"] if one["reference"] == reference and not one["stopped"]]
    if not ops:
        return
    incident = f"move:{reference}:{report['seq']}"
    key = {"machine": machine, "epoch": report["epoch"]}
    _note(state, ops, machine, report, incident)
    writer = loss._writer(state, loaded, repository, hub_name)
    if writer == hub_name:
        write_ledger.hold(state, repository, incident, machine, report["epoch"])
        write_ledger.reconcile(state, repository, incident, machine, report["epoch"], ops)
    else:       # in the order queued: the writer takes the hold before the reconciliation
        args = _args(incident, key, repository, ops)
        store.enqueue(state, writer, "hold", {name: args[name] for name in ("repository", "incident", "runner", "epoch")})
        store.enqueue(state, writer, "reconcile", args)

    def confirm(data):
        for rec in data["registered"].values():
            if rec["incident"] == incident:
                rec["confirmed"] = True
    _change(state, confirm)


def _reconcile_one(server, hub_name, id, row, repository, report, log):
    state = server.state
    if repository in writers.handoffs(state):
        return
    writer = loss._writer(state, server.loaded, repository, hub_name)
    if row.get("released", {}).get(repository) == writer and writer != hub_name:
        return
    data = load(state)
    machine = row["machine"]
    if writer == hub_name:
        if not any((held.incident, held.runner, held.epoch) == (id, machine, row["epoch"]) for held in write_ledger.holds(state, repository)):
            # released already: a crash after the release and before the confirmation leaves the noted operations open on the
            # ledger and unconfirmed, so confirm those that are really there (never one the ledger does not hold)
            on_ledger = {found.op.id for found in write_ledger.open_ops(state, repository)}
            noted = [one for one, rec in data["registered"].items()
                     if (rec["incident"], rec["repository"], rec["confirmed"]) == (id, repository, False) and one in on_ledger]
            if noted or row.get("released", {}).get(repository) != writer:
                _confirm(state, id, repository, writer)
            return
        ops = _ops(data, report, machine, repository)
        _note(state, ops, machine, report, id)     # first: a crash after the release still finds what to settle
        write_ledger.reconcile(state, repository, id, machine, row["epoch"], ops)
        _confirm(state, id, repository, writer)
        return
    machines = store.machines(state)
    key = f"{id}|{repository}"
    pending = data["pending"].get(key)
    if pending is None or pending["writer"] != writer:
        pending = {"writer": writer, "command": None}
    queued, result = (False, None) if pending["command"] is None else store.command_state(state, pending["command"])
    if result is None:
        if pending["command"] is None or not queued:
            if writer not in machines or not channel.online(machines[writer], server.loaded):
                return
            ops = _ops(data, report, machine, repository)
            _note(state, ops, machine, report, id)
            pending["command"] = store.enqueue(state, writer, "reconcile", _args(id, row, repository, ops)).id
        _change(state, lambda found: found["pending"].__setitem__(key, pending))
        return
    body = result.detail.get("body")
    if result.outcome == "ok" and _agrees(body, writer, id, row):
        _confirm(state, id, repository, writer)
        return
    log(f"fleet: writer {writer} did not reconcile the hold of {repository}: {result.detail.get('reason') or result.outcome}")
    pending["command"] = None       # asked again at the next tick
    _change(state, lambda found: found["pending"].__setitem__(key, pending))


def _settle(server, hub_name, data, log):
    """Settle `done` the operations registered here whose runner now confirms the handle stopped, in a report later than the one
    that registered it. The settle of another writer is queued: it stays until that machine takes it."""
    from .hub import RelayWriter
    state = server.state
    for id, rec in data["registered"].items():
        report = data["reports"].get(rec["machine"])
        if not rec["confirmed"] or report is None or report["epoch"] != rec["epoch"] or report["seq"] <= rec["seq"]:
            continue
        if not any((one["reference"], one["handle"], one["stopped"]) == (rec["reference"], rec["handle"], True) for one in report["handles"]):
            continue
        repository = rec["repository"]
        if repository in writers.handoffs(state):
            continue
        writer = loss._writer(state, server.loaded, repository, hub_name)
        if writer == hub_name:
            write_ledger.settle(state, repository, id, "done", None)
        elif writer in store.machines(state):
            if not RelayWriter(state, writer, server.loaded, log=log).settle(repository, id, "done", None):
                continue        # not queued: the record stays and the next pass asks again
        else:
            continue
        _change(state, lambda found: found["registered"].pop(id, None))


def step(server, hub_name, log=print):
    """One pass: reconcile every hold a closed incident left that its runner's report allows, then settle what is confirmed."""
    state = server.state
    try:
        incidents, data = loss.incidents(state), load(state)
    except UNREADABLE as error:
        log(f"fleet: the holds are not reconciled: {error}")
        return
    for id, row in sorted(incidents.items()):
        if row["state"] != "done" or not row.get("ask"):
            continue
        report = data["reports"].get(row["machine"])
        for repository in row["repositories"]:
            if not authoritative(report, row, repository):
                continue
            try:
                _reconcile_one(server, hub_name, id, row, repository, report, log)
            except (*UNREADABLE, write_ledger.Moved) as error:
                log(f"fleet: the hold of {repository} is not reconciled: {error}")
    try:
        _settle(server, hub_name, load(state), log)
    except UNREADABLE as error:
        log(f"fleet: the legacy operations are not settled: {error}")
