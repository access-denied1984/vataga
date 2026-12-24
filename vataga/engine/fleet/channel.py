"""The hub's side of the poll channel (C5): heartbeat, the answer to a poll, and who is online (C9)."""
import threading
from datetime import datetime, timezone

from .. import settings
from . import clock, keys, known, ledger, replica, store, writers

NOTIFY: dict[str, threading.Event] = {}     # a machine's poll waits on its event; `store.enqueue` sets it
SEEN: dict[str, float] = {}                 # machine -> elapsed() at the receipt of its latest poll
BOOT = clock.elapsed()                      # a machine never seen since this start counts as seen now: offline comes later
LOCK = threading.Lock()
ANSWERED = threading.Condition()       # who waits for a command's result; `store.record_result` wakes them


def event(name):
    with LOCK:
        return NOTIFY.setdefault(name, threading.Event())


def notify(name):
    event(name).set()


def answered():
    with ANSWERED:
        ANSWERED.notify_all()


def await_result(state, id, seconds) -> store.Result | None:
    """The result of the command `id`, waited for up to `seconds`; None when none came."""
    until = clock.elapsed() + seconds
    with ANSWERED:       # held from each look to the wait: a result recorded in between is not missed
        while (found := store.result_of(state, id)) is None:
            left = until - clock.elapsed()
            if left <= 0 or not ANSWERED.wait(left):
                return store.result_of(state, id)
    return found


def online(machine, loaded):
    if machine.hub:
        return True
    if machine.last_seen is None:
        return False
    window = loaded.value("lease.ttl") + loaded.value("hub.poll_wait")
    return clock.elapsed() - SEEN.get(machine.name, BOOT) <= window


def moment():
    return datetime.now(timezone.utc)


def tell_wake(state, machine, reference, why) -> store.Command | None:
    """Queue `wake` for `reference` at its runner, unless one waits unanswered there."""
    if any(command.kind == "wake" and command.args.get("reference") == reference for command in store.pending(state, machine)):
        return None
    return store.enqueue(state, machine, "wake", {"reference": reference, "why": why})


def heartbeat(state, name: str, token_sha256: str, body: dict, now) -> store.Machine | None:
    """Record a poll: the snapshot the runner reported and the time.
    None, recording nothing, when the machine of this token is revoked."""
    at = now.isoformat()
    row = store.touch_machine(state, name, token_sha256, {
        "last_seen": at, "poll_sent_at": body.get("sent_at") or None,
        "version": str(body.get("version") or ""), "commit": str(body.get("commit") or ""),
        "api_url": str(body.get("api_url") or ""), "listen_url": str(body.get("listen_url") or ""),
        "slots_free": int(body.get("slots_free") or 0), "slots_total": int(body.get("slots_total") or 0),
        "capabilities": body.get("capabilities") if isinstance(body.get("capabilities"), dict) else {},
        "running": ledger.reported(body.get("running"), body.get("capabilities")),
        "problems": body.get("problems") if isinstance(body.get("problems"), list) else []})
    if row is None:
        return None
    SEEN[name] = clock.elapsed()
    return row


def record(state, loaded, machine, results):
    """Store the results a runner reports, each once, for commands of this machine only."""
    keep = loaded.value("hub.result_keep")
    mine = {command.id for command in store.pending(state, machine.name)} | store.withdrawn(state, machine.name)
    for one in results if isinstance(results, list) else []:
        if isinstance(one, dict) and one.get("id") in mine and isinstance(one.get("outcome"), str):
            detail = one.get("detail") if isinstance(one.get("detail"), dict) else {}
            take(state, machine.name, store.Result(one["id"], one["outcome"], detail, store.now_text()), keep)


def take(state, name, result, keep):
    """Store a result of the machine `name`. A grant of an `admit` the hub gave up on is settled `failed`: the hub sent
    nothing. Only that answer says the command opened the grant; a legacy write (`run`) is begun only on `granted`, so its grant stays open."""
    store.record_result(state, result, keep)
    command = store.take_withdrawn(state, name, result.id)      # after the record: `withdraw` sees one or the other
    body = result.detail.get("body")
    if command is None or command.kind != "admit" or not isinstance(body, dict) or body.get("result") != "granted":
        return
    op = command.args["op"]
    if op["port"] != "run":
        store.enqueue(state, name, "settle", {"repository": op["repository"], "id": op["id"], "outcome": "failed",
                                              "result": None})


def sent_keys(loaded):
    def build():
        found = {}
        for repository in loaded.names("repositories"):
            try:
                found[repository] = settings.load(repository, machine_file=loaded.files[settings.MACHINE],
                                                  shipped=loaded.shipped, others_stop=True)
            except settings.SettingsError:      # it is stopped, and its notice says why
                continue
        return keys.render(found or {"": loaded})
    return loaded.derived("fleet.keys", build)


def term_row(state):
    return store.read(store.folder(state), "term.json", None)


def answer(state, loaded, machine, body, now, held_until) -> dict:
    """The poll's answer. `held_until` is an `elapsed()` time, or None to answer at once: with no pending command the
    answer waits for one until then."""
    signal = event(machine.name)
    signal.clear()
    commands = store.pending(state, machine.name)
    while not commands and held_until is not None:
        left = held_until - clock.elapsed()
        if left <= 0 or not signal.wait(left):
            break
        signal.clear()
        commands = store.pending(state, machine.name)
    from . import reconcile       # reconcile imports loss, which imports this module
    from ...dispatch.adapters import hub as hub_leases       # which imports this module
    hubs = [one for one in store.machines(state).values() if one.hub]
    row = term_row(state)
    elsewhere = known.providers_elsewhere(state, loaded)
    known.write(loaded.files[settings.MACHINE].parent, elsewhere)       # the hub loads what it offers its runners (C16)
    sent = sent_keys(loaded)
    newest = ledger.ingest(state, machine.name, body.get("readings"), loaded.value("report.readings_keep"))
    acked = replica.append(state, machine.name, body.get("journal"))
    hub_leases.heard(state, loaded, body.get("journal"), acked)
    return {"term": None if row is None else [row["number"], row["name"]],
            "hub_url": (row or {}).get("hub_url") or loaded.value("hub.listen_url"),
            "hub_commit": hubs[0].commit if hubs else "",
            "commands": [vars(command) for command in commands],
            "keys": sent, "keys_sha": keys.sha(sent), "providers": elsewhere,
            "writers": writers.table(state),
            "unprotected": {"asks": reconcile.asks(state, loaded, machine.name)},
            "tokens": {one.name: one.token_sha256 for one in store.machines(state).values()},    # hashes only: a promoted runner rebuilds the rows
            "acks": {"journal": acked, "readings": newest},
            "ledger": {"latest": ledger.latest(state, loaded), "running": ledger.running(state, loaded), "at": now.isoformat()}}
