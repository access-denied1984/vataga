"""A machine that joined a hub: it asks the hub for work (C5), runs the commands it gets (C6) and holds the tasks leased to it.

The poll thread only talks to the hub and hands each answer over through a queue; everything that touches the daemon
(the term, the hub's keys, the commands and their results) happens in `tick`, in the daemon's thread, before `dispatch`.
"""
import json
import os
import queue
import re
import subprocess
import threading
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from .. import branches, events, machine_file as machine_files, model_use, providers as provider_checks, refs, runtimes, settings
from ..agents import NAMES
from ..journal import Journal
from ..writes import context
from ..writes import ledger as write_ledger
from . import begun as begun_, clock, keys, known as known_providers, ledger, reconcile, replica, store
from .ports import Here, Hold

STATE_FILE = "runner.json"
UPDATE_FILE = "update.json"             # the `update` command being carried out: {id, commit, state}; removed once its result is kept
COMMIT = re.compile("[0-9a-f]{40}")
RESULTS_FILE = "results.json"           # results the hub does not have yet
REVOKED = "this hub refused the machine"
REVOKED_TOKEN = "revoked"
UNKNOWN = "unknown command"
EPOCH = re.compile("[0-9a-f]{32}")
NO_LEASE = {"id": "", "seq": 0, "term": [0, ""]}       # a lease the hub did not describe


class Revoked(Exception):
    """The hub answered 401: it no longer knows the machine's token."""


class Moved(Exception):
    """The hub answered 409 with a higher term: `hub.url` now names the hub of that term and the next poll goes there."""


class Pending(Exception):
    """A handler's work is not finished: the command is tried again at the next tick."""


def parse(daemon, reference):
    repository = reference.rpartition("#")[0] if isinstance(reference, str) else ""
    if repository not in daemon.served():
        raise ValueError(f"{reference!r} is not a task of a repository served here")
    return refs.parse(daemon.loaded_of(repository), reference)


def handle_start(daemon, args):
    runner = daemon.fleet
    try:
        ref = parse(daemon, args.get("reference"))
    except ValueError as error:
        return "refused", {"reason": str(error)}
    sent = args.get("term")
    if runner.term is not None and isinstance(sent, list) and len(sent) == 2 and tuple(sent) < runner.term:
        return "refused", {"reason": "the term of the command is older than the hub's"}
    lease = args.get("lease")
    if lease is not None and not (isinstance(lease, dict) and isinstance(lease.get("id"), str) and type(lease.get("seq")) is int):
        return "refused", {"reason": "the lease of the command is malformed"}
    term = list(sent if isinstance(sent, list) and len(sent) == 2 else runner.term or NO_LEASE["term"])
    if lease is not None:
        runner.lease(ref.text(), {"id": lease["id"], "seq": lease["seq"], "term": term})
    elif runner.lease_of(ref.text()) is None:       # a `start` without a lease keeps the one already stored
        runner.lease(ref.text(), {**NO_LEASE, "term": term})
    daemon.add(ref, "leased")
    daemon.wake(ref.text(), "leased")
    return "ok", {}


def handle_wake(daemon, args):
    reference = args.get("reference")
    if reference not in daemon.known:
        return "unknown", {}
    daemon.wake(reference, str(args.get("why") or "hub"))
    return "ok", {}


def handle_release(daemon, args):
    """Stop what runs, and report `ok` only once every process of the task is gone (the command is tried again until then)."""
    from .. import inbox, run
    from ..rounds import last_ended
    runner, reference = daemon.fleet, args.get("reference")
    known = daemon.known.get(reference)
    if reference not in runner.leases and known is None:
        return "ok", {}
    if known is None:
        raise Pending()
    engine = daemon.engine(known.repository)
    if engine is None:
        raise Pending()
    journal = Journal(known.repository, known.ref.name(), engine.state)
    entries = journal.read()
    handles = run.running_handles(entries[last_ended(entries) + 1:])
    if handles or reference in daemon.busy or daemon.flying.get(reference):
        if handles and not run.stopping_of(entries):
            try:
                inbox.stop_task(engine, known.ref)
            except inbox.AnswerError:
                pass
        raise Pending()
    journal.append({"action": "released", "source": "engine"})
    runner.forget(reference)
    daemon.known.pop(reference, None)
    daemon.woken.pop(reference, None)
    daemon.fleet_waits.pop(reference, None)
    return "ok", {}


def owner_action(daemon, args, act, refused):
    """An owner's action relayed by the hub: the result's detail is `{status, body}`, what the local route answers (C7)."""
    from .. import inbox
    reference = args.get("reference")
    repository = reference.rpartition("#")[0] if isinstance(reference, str) else ""
    engine = daemon.engine(repository) if repository in daemon.served() else None
    if engine is None:
        return "ok", {"status": 404, "body": {"error": f"unknown repository {repository!r}"}}
    try:
        ref = refs.parse(engine.loaded, reference)
    except ValueError as error:
        return "ok", {"status": 400, "body": {"error": str(error)}}
    try:
        body = act(engine, ref)
    except inbox.AnswerError as error:
        return "ok", {"status": refused, "body": {"error": str(error)}}
    daemon.kick.set()
    return "ok", {"status": 200, "body": body}


def handle_stop(daemon, args):
    from .. import inbox
    return owner_action(daemon, args, lambda engine, ref: inbox.stop_task(engine, ref) or {"ok": True}, 409)


def handle_restart(daemon, args):
    from .. import inbox
    keep = args.get("keep_branch") is True
    return owner_action(daemon, args, lambda engine, ref: inbox.restart_task(engine, ref, keep_branch=keep) or {"ok": True}, 409)


def handle_repin(daemon, args):
    from .. import repin
    return owner_action(daemon, args, repin.repin, 422)


def handle_chat(daemon, args):
    """The owner's chat relayed by the hub: `{reference, entry, text}` is sent here (`chat.send`), `{reference, id}` reads one message
    of this machine's outbox. An agent may take long to reply, so it is sent in the pool and the command waits for it. The command's id
    is the message's: a command delivered again after a restart sends no second message."""
    from .. import chat
    sending = args.get("sending")           # set below: the command is tried again with the same `args`
    if sending is None:
        reference, text, entry, id = (args.get(key) for key in ("reference", "text", "entry", "id"))
        repository = reference.rpartition("#")[0] if isinstance(reference, str) else ""
        engine = daemon.engine(repository) if repository in daemon.served() else None
        if engine is None:
            return "ok", {"status": 404, "body": {"error": f"unknown repository {repository!r}"}}
        sends = isinstance(text, str) and text.strip() and (entry is None or type(entry) is int)
        try:
            if not (sends or isinstance(id, str)):
                raise ValueError("expected {reference, entry, text} or {reference, id}")
            ref = refs.parse(engine.loaded, reference)
        except ValueError as error:
            return "ok", {"status": 400, "body": {"error": str(error)}}
        if isinstance(id, str):
            try:
                return "ok", {"status": 200, "body": chat.get(engine, ref, id)}
            except KeyError:
                return "ok", {"status": 404, "body": {"error": "no such message"}}
        def admit():
            found = chat.send(engine, ref, text, entry, args["command_id"], flush_now=False)      # the daemon loop sends it under the slot check
            daemon.ask_chat(ref)
            return found
        sending = args["sending"] = daemon.pool.submit(admit)
        sending.add_done_callback(lambda _: daemon.kick.set())
    if not sending.done():
        raise Pending()
    from .. import inbox
    try:
        found = sending.result()
    except inbox.AnswerError as error:
        return "ok", {"status": 409, "body": {"error": str(error)}}
    return "ok", {"status": chat.status_of(found), "body": found}


def handle_answer(daemon, args):
    """An owner's answer relayed by the hub, recorded in this machine's journal; a busy task keeps it for the next tick."""
    from .. import inbox
    qid = args.get("qid")
    try:
        repository = inbox.parse_qid(qid)[0]
    except (ValueError, AttributeError):
        return "ok", {"status": 400, "body": {"error": f"{qid!r} is not a question"}}
    if repository not in daemon.served():
        return "ok", {"status": 404, "body": {"error": f"unknown repository {repository!r}"}}
    engine = daemon.engine(repository)
    if engine is None:
        raise Pending()
    try:
        found = inbox.apply_answer(engine, qid, args)
    except inbox.BadOption as error:
        return "ok", {"status": 409, "body": {"error": str(error), "options": error.options}}
    except inbox.AnswerError as error:
        if str(error) == "busy":
            raise Pending() from None
        return "ok", {"status": 409, "body": {"error": str(error)}}
    daemon.kick.set()
    return "ok", {"status": 200, "body": {"ok": True, **found}}


def handle_told(daemon, args):
    """Close a delivered notice in the owning machine's journal."""
    from .. import inbox
    qid = args.get("qid")
    try:
        repository, name, _ = inbox.parse_qid(qid)
        if name != "0" or repository not in daemon.served():
            return "refused", {"reason": "not a served notice"}
        inbox.close_told(daemon.state, qid, daemon.value("inbox.answer_wait"))
    except (ValueError, AttributeError):
        return "refused", {"reason": "invalid notice"}
    except inbox.AnswerError:
        raise Pending() from None
    return "ok", {}


def settings_server(daemon):
    """What `api.get_settings` and `api.put_settings` read of a server, for a command of the hub."""
    if daemon.event_log is None:
        daemon.event_log = events.Log(daemon.state, daemon.value("api.events_keep"))
    return SimpleNamespace(daemon=daemon, loaded=daemon.loaded, events=daemon.event_log)


def handle_settings_get(daemon, args):
    from .. import api
    status, body = api.get_settings(settings_server(daemon), {"section": args.get("section")}, {":listener": api.LOCAL}, b"")
    return "ok", {"status": status, "body": body}


def handle_settings_put(daemon, args):
    """The owner's write relayed by the hub, as the local route makes it; a key the fleet's layer holds is the hub's to set."""
    from .. import api
    set_, reset = args.get("set") or {}, args.get("reset") or []
    for key in [*(set_ if isinstance(set_, dict) else []), *(reset if isinstance(reset, list) else [])]:
        try:
            found = settings.parse_key(key)
        except (ValueError, TypeError):
            continue                        # the write below says what is wrong with it
        if settings.leaf_of(found) is not None and not settings.is_own(key):
            return "ok", {"status": 400, "body": {"error": f"{key} is decided by the hub"}}
    if isinstance(set_, dict) and (refused := settings.check_pause_write(set_)):
        return "ok", {"status": 400, "body": {"path": refused.split(" ")[0], "error": refused}}
    body = json.dumps({"version": args.get("version"), "set": set_, "reset": reset}).encode("utf-8")
    status, found = api.put_settings(settings_server(daemon), {}, {":listener": api.LOCAL}, body)
    return "ok", {"status": status, "body": found}


def handle_provider_stop(daemon, args):
    """`provider.stop {provider}` (C11): the hub's stop-runs of a provider this machine declares, answered as the local route answers."""
    from .. import api
    provider = args.get("provider")
    if not (isinstance(provider, str) and provider):
        return "refused", {"reason": "expected {provider}"}
    status, found = api.post_stop_runs(settings_server(daemon), {}, {":name": provider}, b"")
    return "ok", {"status": status, "body": found}


def handle_admit(daemon, args):
    """Another machine's write of a repository this one is the writer of: admitted by the ledger here (C11). The command
    delivered again is answered from its stored result and not admitted twice."""
    from . import remote_writer, routes       # both import this package's runner
    op, reference = routes.op_of(args.get("op")), args.get("reference")
    if op is None or not (reference is None or isinstance(reference, str)):
        return "refused", {"reason": "expected {op, reference}"}
    found = write_ledger.admit(daemon.fleet.state, op, reference)
    return "ok", {"status": 200, "body": remote_writer.wire(found)}


def handle_settle(daemon, args):
    repository, id, outcome = (args.get(key) for key in ("repository", "id", "outcome"))
    if not (isinstance(repository, str) and isinstance(id, str) and outcome in ("done", "failed")):
        return "refused", {"reason": "expected {repository, id, outcome, result}"}
    settled = write_ledger.settle(daemon.fleet.state, repository, id, outcome, args.get("result"))
    return "ok", {"status": 200, "body": {"result": "settled" if settled else "not open"}}


def handle_fence(daemon, args):
    repository, reference, generation = (args.get(key) for key in ("repository", "reference", "generation"))
    if not (isinstance(repository, str) and isinstance(reference, str)
            and isinstance(generation, list) and [type(part) for part in generation] == [int, str, int]):
        return "refused", {"reason": "expected {repository, reference, generation}"}
    write_ledger.fence(daemon.fleet.state, repository, reference, generation)
    return "ok", {"status": 200, "body": {"result": "fenced"}}


def handle_hold(daemon, args):
    """A fleet protocol's `hold {repository, incident, runner, epoch}`: bar every later admission of the repository on this
    writer's ledger. The result is the durable acknowledgement, written before it is sent, and a repeat of the command gets
    the same `open` as `already`. Only a separate reconciliation releases it. `open` (a handover's) carries the hold of the
    previous writer with the ids it had open; without it the hold is a new one and a handed-over ledger refuses it."""
    repository, key = args.get("repository"), [args.get(name) for name in ("incident", "runner", "epoch")]
    carried = args.get("open")
    if not (isinstance(repository, str) and repository and all(isinstance(part, str) and part for part in key)
            and (carried is None or isinstance(carried, list) and all(isinstance(id, str) for id in carried))):
        return "refused", {"reason": "expected {repository, incident, runner, epoch[, open]}"}
    try:
        ack = write_ledger.hold(daemon.fleet.state, repository, *key, carried=carried)
    except write_ledger.LedgerError:
        return "refused", {"reason": "the write ledger cannot be read"}
    except write_ledger.Moved as moved:
        return "refused", {"reason": str(moved)}
    return "ok", {"status": 200, "body": {"result": ack.status, "incident": ack.incident, "runner": ack.runner,
                                          "epoch": ack.epoch, "open": list(ack.open), "writer": daemon.fleet.name}}


def handle_handoff(daemon, args):
    """The writer of a repository changes (W9). To another machine: this one's ledger is handed over once nothing is open
    in it. To this one: a ledger it handed over earlier admits again."""
    repository, to = args.get("repository"), args.get("to")
    if not (isinstance(repository, str) and isinstance(to, str) and to):
        return "refused", {"reason": "expected {repository, to}"}
    if to == daemon.fleet.name:
        write_ledger.take_over(daemon.fleet.state, repository)
        found = "taken"
    else:
        try:
            found, held = write_ledger.handover(daemon.fleet.state, repository, to)
        except write_ledger.LedgerError:
            return "refused", {"reason": "the write ledger cannot be read"}
        return "ok", {"status": 200, "body": {"result": found, "writer": daemon.fleet.name, "holds": [
            {"incident": ack.incident, "runner": ack.runner, "epoch": ack.epoch, "open": list(ack.open)} for ack in held]}}
    return "ok", {"status": 200, "body": {"result": found}}


def handle_reconcile(daemon, args):
    """A fleet protocol's `reconcile {repository, incident, runner, epoch, ops}`: on this writer's ledger register the actual legacy
    operations of a runner that is back and release its hold, in one step (`writes/ledger.reconcile`). Written before it is answered;
    a repeat answers `not held`."""
    from . import routes       # routes imports this package's runner
    repository, key, listed = args.get("repository"), [args.get(name) for name in ("incident", "runner", "epoch")], args.get("ops")
    if not (isinstance(repository, str) and repository and all(isinstance(part, str) and part for part in key) and isinstance(listed, list)):
        return "refused", {"reason": "expected {repository, incident, runner, epoch, ops}"}
    ops = []
    for one in listed:
        op = routes.op_of(one.get("op")) if isinstance(one, dict) else None
        if op is None or not isinstance(one.get("reference"), str):
            return "refused", {"reason": "ops are {op, reference}"}
        ops.append((op, one["reference"]))
    try:
        found = write_ledger.reconcile(daemon.fleet.state, repository, *key, ops)
    except write_ledger.LedgerError:
        return "refused", {"reason": "the write ledger cannot be read"}
    except (write_ledger.Moved, ValueError) as error:
        return "refused", {"reason": str(error)}
    return "ok", {"status": 200, "body": {"result": found, "incident": key[0], "runner": key[1], "epoch": key[2], "writer": daemon.fleet.name}}


def handle_update(daemon, args):
    """`update <commit>` (U2): no new step starts; once none runs the checkout is fast-forwarded to the commit and the daemon exits
    with `RESTART_CODE`. The command is recorded first in `update.json`; the restarted runner reports its result (`Runner.finish_update`).
    Pending until then; `cannot update` when the checkout cannot reach the commit, `updated` when it was there already."""
    from ..daemon import CannotUpdate
    runner, commit, id = daemon.fleet, args.get("commit"), args.get("command_id")
    if not (isinstance(commit, str) and COMMIT.fullmatch(commit) and isinstance(id, str)):
        return "refused", {"reason": "expected {commit}: a full commit hash"}
    root = store.folder(runner.state)
    root.mkdir(parents=True, exist_ok=True)
    if store.read(root, UPDATE_FILE, {}).get("id") != id:
        store.write(root, UPDATE_FILE, {"id": id, "commit": commit, "state": "waiting"})
    try:
        if not daemon.update_to(commit):
            raise Pending()
    except CannotUpdate as error:
        (root / UPDATE_FILE).unlink(missing_ok=True)
        return "cannot update", {"reason": str(error)}
    (root / UPDATE_FILE).unlink(missing_ok=True)
    return "updated", {"commit": commit}


HANDLERS = {"reconcile": handle_reconcile, "handoff": handle_handoff, "hold": handle_hold, "admit": handle_admit, "settle": handle_settle, "fence": handle_fence, "answer": handle_answer, "told": handle_told, "start": handle_start, "wake": handle_wake, "release": handle_release,
            "stop": handle_stop, "restart": handle_restart, "repin": handle_repin,
            "update": handle_update, "settings.get": handle_settings_get, "settings.put": handle_settings_put, "provider.stop": handle_provider_stop, "chat": handle_chat}


def promotion(state):
    """What `hub promote` takes from this machine's runner state: `(term, tokens, writers)` as the hub last said, read from
    the file, so it works from any process and after a crash."""
    saved = store.read(store.folder(Path(state)), STATE_FILE, {})
    term = saved.get("term")
    return (tuple(term) if term else None), dict(saved.get("tokens") or {}), dict(saved.get("writers") or {})


class Runner:
    def __init__(self, loaded, state, machine_file):
        self.loaded, self.state, self.machine_file = loaded, Path(state), Path(machine_file)
        self.name = settings.machine_name(loaded)
        saved = store.read(store.folder(self.state), STATE_FILE, {})
        held = saved.get("leases") or {}
        if isinstance(held, list):                  # an older file kept the references alone
            held = {reference: dict(NO_LEASE) for reference in held}
        self.leases = held                          # reference -> {"id", "seq", "term"}
        self.term = tuple(saved["term"]) if saved.get("term") else None
        self.keys_sha = saved.get("keys_sha")
        self.tokens = saved.get("tokens") or {}     # machine -> sha256 of its token, as the hub last said (never a token)
        self.writers = saved.get("writers") or {}   # repository -> the machine that writes to it, as the hub last said
        self.poll_seq = saved.get("poll_seq", 0)
        self.readings_ack = saved.get("readings_ack")       # the newest `at` of this machine's readings the hub holds
        self.state_lock = threading.RLock()
        stored = saved.get("done_results") or {}    # acknowledged commands, oldest first: id -> result
        self.done = {id: {"id": id, **stored[id]} for id in saved.get("done_ids") or [] if id in stored}
        epoch = saved.get("runner_epoch")   # names this runner state: `poll_seq` counts within it
        if isinstance(epoch, str) and EPOCH.fullmatch(epoch):
            self.epoch = epoch
        else:
            self.epoch = uuid.uuid4().hex
            # A new epoch: the replica's acks and cursor describe the old state and are stale (F12).
            for name in ("offsets.json", "replica-cursor.json"):
                (store.folder(self.state) / name).unlink(missing_ok=True)
            self.save()
        self.sent = None                    # elapsed() when the last successful poll was sent; None: no poll yet since the start
        self.revoked = False
        self.noticed = False
        self.waiting = {}                   # command id -> (kind, args): handled but not finished (a release)
        self.releasing = set()              # references a pending release is stopping: no step starts for them
        self.results = store.read(store.folder(self.state), RESULTS_FILE, [])   # not yet reported: dicts of C5 `results`
        self.snapshot = {}
        self.asks = []                      # the hub's asks of the last answer: the next report of unprotected handles echoes them
        self.cut = None                     # whether the last tick found the machine cut off (a change is logged once)
        self.answers = queue.Queue()
        self.lock = threading.Lock()
        self.drained, self.fresh, self.stopping = threading.Event(), threading.Event(), threading.Event()
        self.thread = None
        self.log = print
        self.daemon = None
        self.url = None                     # the hub a 409 named, until the settings read from the machine file say it too
        self.refused = None                 # the last hub commit a followed update was refused for (`follow`)
        self.heard = False                  # whether a poll since the start has finished: answered, refused or failed

    # the port

    def discovers(self, repository):
        """Cut off, the runner takes new tasks by `hub.fallback`: `own` of the repositories only it may run, `all` of every
        one, `none` of none."""
        daemon = self.daemon
        if daemon is None or not self.heard or not self.cut_off(daemon.loaded):
            return False
        mode = daemon.loaded.value("hub.fallback")
        if mode != "own":
            return mode == "all"
        loaded = self.layer_of(repository)
        return loaded is not None and list(loaded.value(f"repositories.{repository}.machines") or []) == [self.name]

    def notifies(self): return False
    def here(self, reference): return True
    def root_of(self, reference): return None
    def send(self, daemon, reference, placement): raise AssertionError("a runner does not send tasks")

    def place(self, daemon, reference, begun, local_slots):
        self.daemon = daemon
        if reference in self.releasing:
            return Hold("released")
        repository = reference.rpartition("#")[0]
        # Before the first poll ends nothing is taken on the fallback: the answer may bring a lease or a release.
        if reference not in self.leases:
            if self.discovers(repository) and not self.released(daemon, reference):
                return Here()
            return Hold("no lease")
        if self.cut_off(daemon.loaded):
            loaded = self.layer_of(repository)
            if loaded is None or self.shared(loaded, repository) \
                    and not (self.heard and daemon.loaded.value("hub.fallback") == "all"):
                return Hold("hub unreachable")
        return Here()

    def layer_of(self, repository):
        """The settings of a repository with the fleet keys last received; None when they cannot be read."""
        try:
            return self.daemon.load(repository, self.daemon.machine_file)
        except Exception:
            return None

    def released(self, daemon, reference):
        """Whether the hub took the task away and has not started it here again: the journal ends with the release."""
        try:
            ref = parse(daemon, reference)
        except ValueError:
            return False
        engine = daemon.engine(ref.repository)
        if engine is None:
            return False
        entries = Journal(ref.repository, ref.name(), engine.state).read()
        return bool(entries) and entries[-1].get("action") == "released"

    # the clock rule (C9)

    def cut_off(self, loaded):
        """The last successful poll was sent more than `hub.lease_ttl` ago (sleep counts), or none was yet, or the hub refused the machine."""
        if self.revoked or self.sent is None:
            return True
        return clock.elapsed() - self.sent > loaded.value("hub.lease_ttl")

    def shared(self, loaded, repository):
        """More than this machine may run the repository: the hub may move its tasks once the machine is cut off."""
        names = loaded.value(f"repositories.{repository}.machines")
        return bool(names) and bool(set(names) - {self.name})

    # what lives across restarts

    def save(self):
        with self.state_lock:
            root = store.folder(self.state)
            root.mkdir(parents=True, exist_ok=True)
            state = {"leases": dict(self.leases), "term": list(self.term) if self.term else None,
                     "keys_sha": self.keys_sha, "poll_seq": self.poll_seq, "runner_epoch": self.epoch}
            if done := self.done:
                state["done_ids"] = list(done)
                state["done_results"] = {id: {"outcome": row["outcome"], "detail": row["detail"]} for id, row in done.items()}
            if self.readings_ack is not None:
                state["readings_ack"] = self.readings_ack
            if self.writers:
                state["writers"] = self.writers
            if self.tokens:
                state["tokens"] = self.tokens
            store.write(root, STATE_FILE, state)

    def keep_results(self, rows):
        """Store the unreported results, then take them as the ones to send: none is sent before it is on disk.
        The caller holds `self.lock`."""
        root = store.folder(self.state)
        root.mkdir(parents=True, exist_ok=True)
        store.write(root, RESULTS_FILE, rows)
        self.results = rows

    def lease(self, reference, row=None):
        row = dict(row or self.leases.get(reference) or NO_LEASE)
        if self.leases.get(reference) != row:
            self.leases[reference] = row
            self.save()

    def lease_of(self, reference):
        row = self.leases.get(reference)
        return None if row is None else dict(row)

    def generation(self, reference):
        """F13: the generation of this machine's lease row of `reference`: `(0, "", 0)` when no task of it is leased here."""
        row = self.leases.get(reference)
        if row is None:
            return context.NO_GENERATION
        return (*row["term"], row["seq"])

    def forget(self, reference):
        self.releasing.discard(reference)
        if reference in self.leases:
            del self.leases[reference]
            self.save()

    # the daemon's side

    def start(self, daemon):
        self.daemon, self.log = daemon, daemon.log
        self.loaded = daemon.loaded
        context.set_generation_source(self.generation)
        for reference in sorted(self.leases):       # a restart: the tasks leased before it come back without a second `start`
            try:
                daemon.add(parse(daemon, reference), "leased")
            except ValueError as error:
                self.log(f"fleet: {error}")
        self.finish_update(daemon)
        self.publish(daemon)
        self.thread = threading.Thread(target=self.poll_loop, args=(daemon,), daemon=True, name="hub-poll")
        self.thread.start()

    def finish_update(self, daemon):
        """After a restart: the result of the `update` that caused it, kept for the first poll, then `update.json` is removed.
        `updated` when the code runs at its commit, else `cannot update` with the reason."""
        root = store.folder(self.state)
        waiting = store.read(root, UPDATE_FILE, {})
        if not (isinstance(waiting.get("id"), str) and isinstance(waiting.get("commit"), str)):
            (root / UPDATE_FILE).unlink(missing_ok=True)
            return
        if daemon.started_at == waiting["commit"]:
            outcome, detail = "updated", {"commit": waiting["commit"]}
        else:
            outcome, detail = "cannot update", {"reason": f"the daemon restarted at {(daemon.started_at or 'no commit')[:12]}, not {waiting['commit'][:12]}"}
        with self.lock:
            if waiting["id"] not in self.done and not any(one["id"] == waiting["id"] for one in self.results):
                self.keep_results(self.results + [{"id": waiting["id"], "outcome": outcome, "detail": detail}])
            self.note_refusal(waiting["id"], outcome)
        (root / UPDATE_FILE).unlink(missing_ok=True)
        self.fresh.set()

    def stop(self):
        context.set_generation_source(None)
        self.stopping.set()
        self.drained.set()
        self.fresh.set()

    def tick(self, daemon):
        self.daemon, self.loaded, self.log = daemon, daemon.loaded, daemon.log
        while True:
            try:
                kind, answer = self.answers.get_nowait()
            except queue.Empty:
                break
            self.heard = True
            if kind == "revoked":
                self.revoke(daemon)
            elif kind == "answer":
                if isinstance(answer, tuple):
                    answer, began = answer
                    self.apply(daemon, answer)
                    self.sent = began
                else:
                    self.apply(daemon, answer)
        if self.url is not None and daemon.loaded.value("hub.url") == self.url:
            self.url = None                 # the settings say it now
        if self.revoked and not self.noticed:
            self.notice(daemon)
        for id, (kind, args) in list(self.waiting.items()):
            self.run_command(daemon, id, kind, args)
        cut = self.cut_off(daemon.loaded)
        if not cut:
            daemon.found.clear()        # found on the fallback: from here the hub says what this machine takes
        if cut != self.cut:
            self.cut = cut
            self.log("fleet: cut off from the hub" if cut else "fleet: the hub answers again")
        self.publish(daemon)
        self.drained.set()

    def apply(self, daemon, answer):
        term = answer.get("term")
        if isinstance(term, list) and len(term) == 2 and tuple(term) != self.term:
            self.term = (term[0], term[1])
            self.save()
        asked = answer.get("unprotected")
        self.asks = [one for one in asked.get("asks", []) if isinstance(one, str)] if isinstance(asked, dict) and isinstance(asked.get("asks"), list) else []
        writers = answer.get("writers")
        if isinstance(writers, dict) and writers != self.writers and all(isinstance(v, str) for v in writers.values()):
            self.writers = writers
            self.save()
        tokens = answer.get("tokens")
        if isinstance(tokens, dict) and tokens != self.tokens and all(isinstance(k, str) and isinstance(v, str) for k, v in tokens.items()):
            self.tokens = tokens
            self.save()
        elsewhere = answer.get("providers")
        if known_providers.valid(elsewhere):
            known_providers.write(self.machine_file.parent, elsewhere)        # before the keys, which may name a provider of another machine
        sent, sha = answer.get("keys"), answer.get("keys_sha")
        if isinstance(sent, dict) and sha != self.keys_sha and all(isinstance(v, str) for v in sent.values()):
            changed = keys.write(self.machine_file.parent, sent)
            self.keys_sha = sha
            self.save()
            if changed:
                daemon.reload(force=True)
        if isinstance(leases := answer.get("leases"), dict):
            self.take_leases(daemon, leases)        # before the commands: a `release` among them has the last word
        for command in answer.get("commands") or []:
            id = command.get("id") if isinstance(command, dict) else None
            with self.lock:
                known = id in self.waiting or any(one["id"] == id for one in self.results)
                done = self.done.get(id) if isinstance(id, str) else None
                if done is not None and not known:      # handled and acknowledged before: answer again, do not run
                    self.keep_results(self.results + [done])
                    self.fresh.set()
            if isinstance(id, str) and not known and done is None:
                args = command.get("args") if isinstance(command.get("args"), dict) else {}
                if command.get("kind") in ("chat", "update"):
                    args = {**args, "command_id": id}
                self.run_command(daemon, id, str(command.get("kind")), args)
        self.follow(daemon, answer.get("hub_commit"))

    def note_refusal(self, id, outcome):
        """A followed update (`follow-<commit>`) that did not end `updated`, at once, after a wait or after the restart:
        its commit is not tried again until the hub's commit changes."""
        if id.startswith("follow-") and outcome != "updated":
            self.refused = id[len("follow-"):]

    def follow(self, daemon, commit):
        """`hub.follow`: the hub's commit differs from this runner's and is not the last refused one: the update path of an
        `update` command with id `follow-<commit>` starts. A refused commit is not tried again until the hub's commit changes."""
        if isinstance(commit, str) and commit and commit != self.refused:
            self.refused = None                 # the hub's commit changed: the refused one may be tried again
        if not (isinstance(commit, str) and commit and commit != self.refused and commit != daemon.started_at and daemon.loaded.value("hub.follow")):
            return
        id = f"follow-{commit}"
        if id in self.waiting:
            return
        self.run_command(daemon, id, "update", {"commit": commit, "command_id": id})

    def take_leases(self, daemon, leases):
        """Store the hub's lease of a task where this machine holds none, or an older one: the hub adopts the claim of a
        task begun on the fallback, or taken anew under the lease of an ended round, and sends no `start`."""
        rows = {reference: {"id": row["id"], "seq": row["seq"], "term": row["term"]} for reference, row in leases.items()
                if reference not in self.releasing and isinstance(row, dict)
                and isinstance(row.get("id"), str) and type(row.get("seq")) is int
                and isinstance(row.get("term"), list) and len(row["term"]) == 2}
        newer = {reference: row for reference, row in rows.items() if reference in self.leases
                 and (row["term"][0], row["seq"]) > (self.leases[reference]["term"][0], self.leases[reference]["seq"])}
        for reference, row in newer.items():
            self.lease(reference, row)
            daemon.wake(reference, "leased")        # a write refused under the old lease is tried again
        missing = {reference: row for reference, row in rows.items() if reference not in self.leases}
        if not missing:
            return
        begun = self.begun_offsets(daemon)
        for reference, row in missing.items():
            if reference in begun and not self.released(daemon, reference):
                self.lease(reference, row)
                daemon.add(parse(daemon, reference), "leased")
                daemon.wake(reference, "leased")

    def older(self, args):
        """Whether the command carries a term lower than this runner's: the hub that sent it has been replaced."""
        sent = args.get("term")
        return self.term is not None and isinstance(sent, list) and len(sent) == 2 and tuple(sent) < self.term

    def run_command(self, daemon, id, kind, args):
        handler = HANDLERS.get(kind)
        try:
            if self.older(args):
                outcome, detail = "refused", {"reason": "the term of the command is older than the hub's"}
            else:
                outcome, detail = handler(daemon, args) if handler else (UNKNOWN, {})
        except Pending:
            if kind == "release":
                self.releasing.add(args.get("reference"))
            self.waiting[id] = (kind, args)
            return
        except Exception as error:      # a command that fails is refused; the daemon goes on
            outcome, detail = "refused", {"reason": f"{type(error).__name__}: {error}"}
        with self.lock:
            self.keep_results(self.results + [{"id": id, "outcome": outcome, "detail": detail}])
            self.note_refusal(id, outcome)
        self.waiting.pop(id, None)
        self.fresh.set()

    def revoke(self, daemon):
        if not self.revoked:
            self.revoked = True
            self.log(f"fleet: {REVOKED}")

    def notice(self, daemon):
        """The inbox shows once that the hub refused the machine: journal 0 of the first served repository (as `pause_reads` does)."""
        from .. import inbox
        engines = daemon.engines()
        repository = next(iter(engines), None)
        if repository is None:
            return
        notices = Journal(repository, 0, engines[repository].state)
        if inbox.open_ask_of(notices.read(), REVOKED_TOKEN, REVOKED) is None:
            notices.append({"asked": REVOKED, "token": REVOKED_TOKEN, "options": {}, "head": None, "reason": self.loaded.value("hub.url"), "source": "daemon"})
            daemon.inbox_changed = True
        self.noticed = True

    # the snapshot the poll reports

    def begun_offsets(self, daemon):
        return begun_.local_begun(daemon, self.state)

    def commits_ahead(self, engine, ref, entries):
        """The commits the worktree of `ref` holds that the remote has not (C15), on the branch its journal names (`branches.branch_of`);
        None without such a branch or worktree, or when git cannot say."""
        from .. import run      # run reads the fleet through the engine
        branch = branches.branch_of(run.workflow_of(engine, ref), entries)
        if branch is None:
            return None
        made = next((data for entry in reversed(entries)
                     if entry.get("result") == "ok" and (data := entry.get("data") or {}).get("target")), {})
        epic = made.get("epic_branch")      # a member's base; in the epic's own journal it is the counted branch itself
        base = epic if epic and epic != branch else made.get("target")
        try:
            return engine.git.commits_ahead(branch, base, engine.loaded.workflow_value(ref.repository, ref.workflow, "base_from", "remote"))
        except (OSError, subprocess.CalledProcessError) as error:
            self.log(f"fleet: {ref.text()}: the commits of {branch} are not counted: {type(error).__name__}")
            return None

    def managed_report(self, loaded, name, now):
        """C14: a managed provider's state and its own verdict, slots ignored; a check that cannot run closes it with the reason."""
        try:
            is_open, reason, reopens, state = provider_checks.managed_verdict(loaded, name, now, provider_checks.KindContext(self.state, slots=False))
        except (OSError, ValueError, RuntimeError, settings.SettingsError) as error:
            is_open, reason, reopens, state = False, f"unreadable: {error}", None, "failed"
        paused = loaded.value(f"providers.{name}.paused_until")
        return {"runtime": runtimes.of(loaded, name).name, "state": state, "open": is_open, "reason": None if is_open else reason,
                "reopens": reopens.isoformat() if reopens else None, "paused_until": paused if provider_checks.paused(loaded, name, now) is not None else None,
                "at": now.isoformat()}

    def publish(self, daemon):
        loaded = daemon.loaded
        begun, ahead = [], {}
        for reference in sorted(self.leases):
            known, engine = daemon.known.get(reference), None
            engine = daemon.engine(known.repository) if known is not None else None
            if engine is not None:
                journal = Journal(known.repository, known.ref.name(), engine.state)
                try:
                    entries = journal.read()
                except UnicodeDecodeError:
                    data = journal.path.read_bytes()
                    entries = [json.loads(line) for line in data[:data.rfind(b"\n") + 1].splitlines() if line.strip()]
                if entries:
                    begun.append(reference)
                if (count := self.commits_ahead(engine, known.ref, entries)) is not None:
                    ahead[reference] = count
        providers = {name: {"kind": loaded.value(f"providers.{name}.kind"), "models": list(loaded.value(f"providers.{name}.models") or []),
                            "account": provider_checks.account_of(loaded, name)}
                     for name in loaded.names("providers")}
        checks = provider_checks._checks(self.state)
        now = datetime.now(timezone.utc)
        local = {name: self.managed_report(loaded, name, now) for name in providers
                 if providers[name]["kind"] == "local" and runtimes.managed(loaded, name)}
        local.update({name: {"up": check["up"], "at": check["at"]}
                 for name, check in checks.items()
                 if name in providers and providers[name]["kind"] == "local" and isinstance(check, dict)
                 and check.get("url") == loaded.value(f"providers.{name}.url")
                 and isinstance(check.get("up"), bool) and isinstance(check.get("at"), str)
                 and not runtimes.managed(loaded, name)})
        from .. import api
        found = {"version": api.version(), "commit": daemon.started_at or "", "api_url": loaded.value("web.api_url") or "",
                 "listen_url": loaded.value("hub.listen_url") or "", "slots_free": max(daemon.free_slots(), 0),
                 "slots_total": loaded.value("queue.parallel"), "leases": sorted(self.leases), "begun": begun, "commits_ahead": ahead,
                 "begun_offsets": self.begun_offsets(daemon),
                 "capabilities": {"repositories": daemon.served(), "providers": providers, "local": local, "agents": list(NAMES)}}
        if asks := list(self.asks):       # the hub asks what this machine's journals show unprotected, after the asks it names
            try:
                found["unprotected"] = reconcile.sample(daemon, self.state, asks)
            except (OSError, ValueError, UnicodeError, TypeError, KeyError, AttributeError) as error:
                self.log(f"fleet: the unprotected handles are not reported: {type(error).__name__}")
        with self.lock:
            self.snapshot = found
            self.snapshot["term"] = list(self.term) if self.term else None

    # the poll thread

    def poll_loop(self, daemon):
        while not self.stopping.is_set():
            self.drained.clear()
            try:
                answer = self.exchange()
            except Revoked:
                self.answers.put(("revoked", None))
                daemon.kick.set()
                return
            except Moved:
                self.log(f"fleet: following the hub of a higher term at {self.url}")
                daemon.kick.set()
                continue
            except Exception as error:
                self.log(f"fleet: the hub's answer failed: {self.clean(error)}")
                self.answers.put(("failed", None))
                daemon.kick.set()
                self.stopping.wait(self.loaded.value("hub.retry_wait"))
                continue
            self.answers.put(("answer", answer))
            daemon.kick.set()
            self.drained.wait(self.loaded.value("hub.poll_wait"))
            # The hub's long-poll wait is independent of our timeout and lease TTL.
            # Poll immediately at the hub, and pace heartbeats locally instead.
            delay = min(self.loaded.value("hub.poll_wait"), self.loaded.value("hub.lease_ttl") / 2)
            self.fresh.wait(delay)
            self.fresh.clear()

    def follow_term(self, error):
        """A 409 `{term, hub_url}` of a term above this runner's: write that URL as `hub.url` in the machine file. False for any
        other 409 (a lower or equal term, no URL, a body that is not that)."""
        try:
            body = json.loads(error.read().decode("utf-8"))
            term, url = body["term"], body["hub_url"]
            if not (isinstance(term, list) and len(term) == 2 and type(term[0]) is int and isinstance(term[1], str)
                    and isinstance(url, str) and url):
                return False
        except (ValueError, KeyError, TypeError, OSError):
            return False
        if self.term is not None and tuple(term) <= self.term:
            return False
        self.redirected(term[0], term[1], url)
        self.term = (term[0], term[1])      # a term only rises, so a chain of redirects ends
        return True

    def redirected(self, number, name, url):
        file = settings.engine_file(self.machine_file)
        machine_files.transaction(file, machine_files.read(file)[1], lambda text: machine_files.apply(
            text, [machine_files.Change(("hub", "url"), url)]))
        self.url = url

    def token(self):
        path = settings.path_of(self.loaded, "hub.token_file", self.machine_file)
        return path.read_text(encoding="utf-8").strip()

    def clean(self, error):
        """The error as text without the token, wherever it came from."""
        text = f"{type(error).__name__}: {error}"
        try:
            token = self.token()
        except OSError:
            return text
        return text.replace(token, "<token>") if token else text

    def unsent_readings(self):
        """The lines of providers.jsonl from `readings_ack` on, each with its account. The ack is dropped when the line
        written last is older than it: the clock moved back."""
        lines = [line for line in provider_checks._recorded(self.state)
                 if isinstance(line, dict) and ledger.moment(line.get("at")) is not None and isinstance(line.get("provider"), str)]
        acked = ledger.moment(self.readings_ack)
        if acked is not None and lines and ledger.moment(lines[-1]["at"]) < acked:
            self.readings_ack, acked = None, None
            self.save()
        return [{**line, "account": line.get("account") or provider_checks.account_of(self.loaded, line["provider"])}
                for line in lines if acked is None or ledger.moment(line["at"]) >= acked]

    def exchange(self):
        loaded = self.loaded
        token = self.token()
        readings = self.unsent_readings()
        running = model_use.running_of(self.state, loaded.names("providers"))     # counted here: once a poll, off the daemon's thread
        with self.lock:
            sent = list(self.results)
            body = {**self.snapshot, "machine": self.name, "sent_at": datetime.now(timezone.utc).isoformat(),
                    "running": running, "readings": readings, "journal": replica.pending(self.state, store.read(store.folder(self.state), "offsets.json", {}), loaded.value("hub.replica_batch")), "results": sent,
                    "wait": False, "term": list(self.term) if self.term else None}      # the term as of now, not of the last snapshot
        with self.state_lock:
            self.poll_seq += 1
            self.save()
            # Persist the replacement and, on first use, the fleet directory before sending.
            for directory in (store.folder(self.state), self.state):
                fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
            body["poll_seq"] = self.poll_seq
            body["runner_epoch"] = self.epoch
        began = clock.elapsed()
        request = urllib.request.Request((self.url or loaded.value("hub.url")).rstrip("/") + "/api/hub/poll", data=json.dumps(body).encode("utf-8"),
                                         method="POST", headers={"Authorization": f"Machine {token}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=loaded.value("hub.request_timeout")) as reply:
                answer = json.loads(reply.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            if error.code == 401:
                raise Revoked() from None
            if error.code == 409 and self.follow_term(error):
                raise Moved() from None
            raise
        if not isinstance(answer, dict):
            raise ValueError("the hub's answer is not an object")
        acks = answer.get("acks")
        journal_acks = acks.get("journal") if isinstance(acks, dict) else None
        if isinstance(journal_acks, dict):
            with store.locked(self.state) as folder:
                offsets = store.read(folder, "offsets.json", {})
                offsets.update({key: value for key, value in journal_acks.items()
                                if isinstance(key, str) and isinstance(value, int) and not isinstance(value, bool) and value >= 0})
                store.write(folder, "offsets.json", offsets)
        if isinstance(acks, dict) and "readings" in acks:
            acked = acks["readings"]
            if (acked is None or ledger.moment(acked) is not None) and acked != self.readings_ack:
                self.readings_ack = acked
                self.save()
        merged = answer.get("ledger")
        if isinstance(merged, dict) and isinstance(merged.get("latest"), dict):
            with store.locked(self.state) as folder:
                store.write(folder, ledger.LEDGER, merged)
        if sent:
            with self.lock:
                keep = loaded.value("hub.result_keep")
                acknowledged = {one["id"]: one for one in sent}
                older = {id: row for id, row in self.done.items() if id not in acknowledged}
                self.done = dict(list({**older, **acknowledged}.items())[-keep:])    # replaced whole: `save` reads it
                self.save()     # first: a crash before the next write sends a result twice, never runs a command twice
                self.keep_results([one for one in self.results if one["id"] not in acknowledged])
        return answer, began
