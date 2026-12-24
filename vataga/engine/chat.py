"""Chat with a task's agent: the owner's messages to the session of the task's last role (`POST /api/chat`).

The outbox is `<state>/chat/<repository>/<reference name>.jsonl`, append-only, one line per change of a message:
`{id, text, state: "queued", entry?, at}` -> `{id, state: "sending"}` -> `{id, state: "replied", reply, session}` or
`{id, state: "failed", error}`. A message is what its lines say together (the last state wins); `sending` is shown as `sent`.
`sending` records the `handle` of the turn's run. Nothing else is kept: the reply is the last `message` event of that run.

Who may talk when:
- `send` runs under the task's step lock (the one `run.step` holds), so a step cannot start a role between its check and the
  message being admitted. A role step of the task running: the message is queued, and flushed after the step. No session and
  no role running: `NoSession`.
- A step that decides to START a role flushes the outbox first (`run.step`); recovery of a finished role never waits, since it
  is what records the session. The daemon flushes after a task's step ends, once at start and after an update that ends without
  a restart.
- A message is a turn of the adapter's run (`turn`): it holds a slot of `queue.parallel` while it runs. Inside the daemon the daemon
  alone flushes, and only while a slot is free; a message waits `queued` until one is.
- `flush` takes the task's flush lock, so one process sends at a time. A `sending` message that records its turn's handle is not
  sent again after a crash or a restart: the run is waited for and its outcome read. One without a handle is sent. The session is read at flush time: the one at the message's
  journal `entry`, else the last. A message that finds no session
  while no role runs is `failed` with `no agent session`.
- Each send holds `<state>/chat/.sending` shared, whoever makes it, while it records the turn's handle and starts its agent, not
  while the turn runs. The daemon takes it alone to update its code and exit (`hold_sends`): with a start in progress it waits, and
  while it holds it a message stays queued. A turn in flight goes on while the daemon is replaced; the next daemon reads its reply.
"""
import fcntl
import os
import time
import uuid
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

from . import adapter_agent, agents, api_json, events, inbox, isolation, processes, providers, runtimes
from ..agents import protocol
from .agent import FINISHED, RUNNING, UNKNOWN, AgentError
from .journal import Journal, state_root
from .settings import SettingsError

QUEUED, SENDING, REPLIED, FAILED = "queued", "sending", "replied", "failed"
NO_SESSION = "no agent session"
STOPPED = "stopped"
OPEN = (QUEUED, SENDING)
SHOWN = {SENDING: "sent"}           # the page's states: queued | sent | replied | failed


class NoSessionYet(inbox.NoSession):
    """No session is recorded and no role runs: there is nobody to talk to."""


def outbox(engine, ref):
    """The outbox of reference `ref`, read and appended like a journal."""
    return outbox_named(engine, ref.name())


def outbox_named(engine, name):
    """The outbox of the reference called `name`."""
    box = Journal(engine.repository, name, engine.state)
    root = Path(engine.state) if engine.state is not None else state_root()
    box.path = root / "chat" / engine.repository / f"{name}.jsonl"
    return box


def outboxes(state):
    """`[(repository, name)]` that have an outbox under `state`."""
    base = (Path(state) if state is not None else state_root()) / "chat"
    return sorted((str(file.parent.relative_to(base)), file.stem) for file in base.rglob("*.jsonl"))


def gate(state):
    """The file every send holds shared."""
    path = (Path(state) if state is not None else state_root()) / "chat" / ".sending"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path.open("w")


@contextmanager
def sending(state):
    """Whether a message may be sent now; if so, it is counted as in flight until the block ends."""
    with gate(state) as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True


def hold_sends(state):
    """Stop sends, in every process of this state: the open file that does so until it is closed, or None while one is in flight."""
    handle = gate(state)
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        handle.close()
        return None
    return handle


def fold(entries):
    """`{id: message}` in the order the messages were admitted; a message is its lines put together."""
    found = {}
    for entry in entries:
        message = found.setdefault(entry["id"], {"id": entry["id"], "text": None, "state": QUEUED, "reply": None, "session": None,
                                                 "error": None, "entry": None, "handle": None, "stopped": False})
        message.update({key: value for key, value in entry.items() if key in message})
    return found


def chat_json(engine, ref, message):
    return {"id": message["id"], "ref": ref.text(), "workflow": ref.workflow,
            "number": api_json.number_of(engine.loaded, ref), "text": message["text"],
            "state": SHOWN.get(message["state"], message["state"]), "reply": message["reply"], "session": message["session"],
            "error": message["error"]}


def pending(engine, ref):
    """Whether the outbox of reference `ref` holds a message not yet replied or failed."""
    return any(message["state"] in OPEN for message in fold(outbox(engine, ref).read()).values())


def emit(engine, ref, message):
    """The state change as an event of the global log, after it is written; the page re-reads on connect, so a failure loses nothing."""
    try:
        events.Log(engine.state, engine.loaded.value("api.events_keep")).append("chat", {"chat": chat_json(engine, ref, message)})
    except OSError:
        pass


def record(engine, ref, box, entry):
    box.append(entry)
    emit(engine, ref, fold(box.read())[entry["id"]])


def get(engine, ref, id):
    """The message `id` of reference `ref` as `ChatJson`; `KeyError` when the task has no such message."""
    return chat_json(engine, ref, fold(outbox(engine, ref).read())[id])


def status_of(message):
    """The HTTP status of an admitted message: 202 while it is on its way."""
    return 202 if message["state"] in ("queued", "sent") else 200


def running(engine, ref):
    """Whether a role step of the task is started and unfinished: its agent runs, or ended and `run.recover` has not yet
    recorded its session. Either way nothing is sent: the session is chosen after recovery."""
    from . import daemon        # the daemon imports this module
    return bool(daemon.handles_of(inbox.journal_of(engine, ref).read()))


def send(engine, ref, text, entry: int | None = None, id: str | None = None, flush_now: bool = True):
    """Admit the owner's `text` for the agent of reference `ref`; the reply when it is not busy, else the queued message.
    `entry` picks the session of the role result at that journal index (None: the last one at the time it is sent);
    `inbox.AnswerError` when none is recorded there.
    `id` names the message: one the outbox already holds is not admitted again, only flushed and returned.
    With `flush_now` False (inside the daemon: the API, the fleet relay) the message is only admitted; the daemon loop sends it when a slot
    is free, so no thread races its dispatch.

    `NoSessionYet` when there is no session to talk to and no role about to record one; `inbox.AnswerError("busy")` when the
    task's step lock stays taken for `inbox.answer_wait` seconds."""
    journal = inbox.journal_of(engine, ref)
    box = outbox(engine, ref)
    if id is not None and id in fold(box.read()):
        if flush_now:
            flush(engine, ref)
        return get(engine, ref, id)
    message = id or uuid.uuid4().hex
    with inbox.step_lock(journal, engine.loaded.value("inbox.answer_wait")):
        busy = running(engine, ref)
        if entry is not None or not busy:          # a named entry is in the journal already: refused at once when it is bad
            try:
                inbox.chat_target(engine, ref, entry)
            except inbox.NoSession:
                raise NoSessionYet("no agent session yet") from None
        record(engine, ref, box, {"id": message, "text": text, "state": QUEUED, **({} if entry is None else {"entry": entry})})
    if flush_now and not busy:
        flush(engine, ref)
    return get(engine, ref, message)


@contextmanager
def flushing(box):
    path = box.path.with_suffix(".lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


@contextmanager
def settling(box):
    """Serialize Stop requests with the final result of a sending message."""
    path = box.path.with_suffix(".settle.lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def lack_of(engine, model, permission):
    """Why `model`'s client cannot run a chat turn (`run.capability_lacks`: not usable, a hook of the repository it cannot run, no boundary for a
    run that must be isolated, the Hermes gate), or None."""
    from . import run           # run imports this module's neighbours
    lacks = run.capability_lacks(SimpleNamespace(loaded=engine.loaded, engine=engine, role="chat"), "chat", [model], permission == "write")
    return lacks(model) if lacks else None


def model_of(engine, provider, root, handle):
    """`(url, None)` of the model server of the managed `provider`, started for the turn `handle`, which holds its place in `starting`
    from before the start; else `(None, why)`."""
    loaded = engine.loaded
    runtimes.starting(loaded, root, provider, handle)
    deadline = engine.now() + timedelta(seconds=loaded.provider_value(provider, "start_timeout"))
    found = runtimes.of(loaded, provider).ensure(loaded, provider, root, deadline)
    if isinstance(found, runtimes.Failed):
        return None, f"model start failed: {found.reason}"
    runtimes.starting(loaded, root, provider, handle)       # the start may have taken all of `start_timeout`
    return found.url, None


def turn(engine, model, session, folder, text, isolate=False, handle=None, started=None, stopped=lambda: False):
    """`(reply, error)` of one message sent as a turn of the adapter's own run that resumes `session`: a `RunSpec` of kind `chat` with the
    permission `chat.permission` and the repository's hooks, started under `handle` (a turn whose run is already known under it is
    not started again, only waited for), polled every `chat.poll_interval` seconds until it has finished. The reply is the last `message`
    event of the run; a client that cannot run the turn, a run that was stopped or failed is the error. `started` is called once the run is
    known under `handle` (started, or found already running), before the wait: the caller lets go of what only the start needs.
    `stopped()` tells whether the owner's Stop was recorded for the turn: a turn so asked is not started, and one asked while `agent.start` ran
    (the Stop found no run to signal) is stopped once it is known; either way the error is `stopped`.

    On a managed provider the model server is started first and given to the run as its endpoint, a paused provider refuses, and the turn
    holds the model until it has finished (`starting`, then `using` with the pid of the run's leader); its end is the provider's `last_use`."""
    handle = handle or uuid.uuid4().hex
    provider = model.partition(":")[0]
    if not runtimes.managed(engine.loaded, provider):
        return _turn(engine, model, session, folder, text, isolate, handle, started, stopped)
    root = Path(engine.state) if engine.state is not None else state_root()
    ran = []            # filled once the model is up for this turn, or its run is found going on
    try:
        return _turn(engine, model, session, folder, text, isolate, handle, started, stopped, root, ran)
    finally:
        with suppress(OSError):         # the reply stands; an entry left behind goes with its process, and `starting` with its age
            if ran:
                runtimes.touch(root, provider, engine.now())
            runtimes.release_chat(root, provider, handle)


def _turn(engine, model, session, folder, text, isolate, handle, started, stopped, root=None, ran=None):
    """`turn`; `root` is given for a managed provider only."""
    agent, loaded = engine.agent, engine.loaded
    provider = model.partition(":")[0]
    permission = loaded.value("chat.permission", "read")
    secrets = {}
    if agent.poll(handle) == UNKNOWN:
        if stopped():
            return None, STOPPED
        if root and providers.paused(loaded, provider, engine.now()) is not None:
            return None, f"{provider} is paused by the owner"
        if reason := lack_of(engine, model, permission):
            return None, reason
        try:
            secrets = agents.secret_env(loaded, model)
        except SettingsError as error:
            return None, str(error)
        endpoint = None
        if root:
            url, reason = model_of(engine, provider, root, handle)
            if reason:
                return None, reason
            ran.append(handle)
            if stopped():           # the model may take long to start
                return None, STOPPED
            endpoint = protocol.Endpoint(url, agents.key_file_of(loaded, provider))
        where = folder if folder and Path(folder).is_dir() else os.getcwd()
        spec = agents.spec_of(loaded, engine.repository, "chat", model, where, text, None, kind="chat", resume=session, permission=permission,
                              endpoint=endpoint)
        spec = replace(spec, tmpdir=str(adapter_agent.tmp_of(state_root(), where)))
        try:
            agent.start(spec, handle=handle, **({"env": secrets} if secrets else {}), **({"isolate": True} if isolate else {}))
        except (AgentError, OSError) as error:
            return None, str(error)
    if root:
        pid = processes.launch_info(agent.home(handle)).get("pid")
        runtimes.using(root, provider, handle, pid or os.getpid())      # no pid recorded: held as long as this process waits
        ran.append(handle)
    if started:
        started()
    if stopped():                       # a Stop that came while the run was starting found nothing to signal
        agent.stop(handle)
    while (found := agent.poll(handle)) == RUNNING:
        time.sleep(loaded.value("chat.poll_interval", 1))
    if stopped():
        return None, STOPPED
    if found != FINISHED:
        return None, "the run of the turn is gone"
    done = agent.result(handle, hidden=list(secrets.values())) if secrets else agent.result(handle)
    if secrets and hasattr(agent, "scrub"):
        agent.scrub(handle, list(secrets.values()))
    if done["verdict"] != "replied":
        return None, str(done["data"].get("reason") or done["verdict"])
    said = [event["text"] for event in protocol.read_events(agent.home(handle)) if event.get("type") == "message" and isinstance(event.get("text"), str)]
    return (said[-1].strip() if said else ""), None


def stop_turns(engine, ref, force=False):
    """The owner's Stop reaches the turns of reference `ref` that run (a `sending` message records its handle; no journal entry lists it):
    each is stopped as a role's agent is. The request is recorded in the outbox first (a run that has not started, or a daemon that restarts,
    still finds it: `turn`). The states `agent.stop` answered, `[]` with no turn."""
    box, handles = outbox(engine, ref), []
    with settling(box):
        for message in fold(box.read()).values():
            if message["state"] == SENDING and message["handle"]:
                if not message.get("stopped"):
                    box.append({"id": message["id"], "stopped": True})
                handles.append(message["handle"])
    return [engine.agent.stop(handle, force) for handle in handles]


def resuming(engine, ref):
    """Whether the outbox of reference `ref` holds a message whose turn was started (it records its handle) and not settled: the run goes on,
    or ended, without the daemon that started it."""
    return any(message["state"] == SENDING and message["handle"] for message in fold(outbox(engine, ref).read()).values())


def newer_turns(engine, ref):
    """The handles of the open turns of reference `ref` that a newer release started: they count as running, and are read once it is installed."""
    return newer_in(engine, outbox(engine, ref))


def newer_in(engine, box):
    """The handles of the open turns in the outbox `box` that a newer release started."""
    from . import run           # run imports this module's neighbours
    return [m["handle"] for m in fold(box.read()).values()
            if m["state"] == SENDING and m["handle"] and run.newer_format(engine, m["handle"])]


def wait_on_newer(engine, ref):
    """Whether a turn of `ref` waits on a newer release: then the notice names it and nothing is sent or polled."""
    from . import run
    found = newer_turns(engine, ref)
    for handle in found:
        run.note_newer(engine, handle)
    return bool(found)


def flush(engine, ref):
    """Send the queued (and the unfinished `sending`) messages of reference `ref`, oldest first, while no role of it runs.

    Marks each `sending` with the handle of its turn, runs the turn (`turn`) with the session of the message's entry, else of the last role at
    this moment, and records `replied` or `failed`; a `sending` message that records its handle (the daemon restarted) is not sent again: its
    run is read. The messages this call settled, as `ChatJson`."""
    box = outbox(engine, ref)
    settled = []
    with flushing(box):
        while True:
            todo = [m for m in fold(box.read()).values() if m["state"] in OPEN]
            if not todo or running(engine, ref) or wait_on_newer(engine, ref):
                return settled
            message = todo[0]
            with ExitStack() as hold:       # the send gate is held while the turn is recorded and started, not while it runs
                if not hold.enter_context(sending(engine.state)):
                    return settled
                handle = message["handle"] or uuid.uuid4().hex
                if not message["handle"]:
                    record(engine, ref, box, {"id": message["id"], "state": SENDING, "handle": handle})
                try:
                    model, session, folder = inbox.chat_target(engine, ref, message["entry"])
                except inbox.NoSession:
                    answer, error = None, NO_SESSION
                except inbox.AnswerError as exc:
                    answer, error = None, str(exc)
                else:
                    isolate = isolation.required(engine.loaded, engine.repository)
                    reason = isolation.check(engine.loaded, folder if folder and Path(folder).is_dir() else None) if isolate else None
                    if reason:
                        answer, error = None, f"isolation required for {engine.repository}: {reason}"
                    else:
                        answer, error = turn(engine, model, session, folder, message["text"], isolate, handle, hold.close,
                                             lambda: fold(box.read())[message["id"]]["stopped"])
                with settling(box):
                    if fold(box.read())[message["id"]]["stopped"]:
                        answer, error = None, STOPPED
                    record(engine, ref, box, {"id": message["id"], "state": FAILED, "error": error} if error is not None else
                           {"id": message["id"], "state": REPLIED, "reply": answer, "session": session})
            settled.append(get(engine, ref, message["id"]))
