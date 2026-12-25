"""Chat with a task's agent (vataga/engine/chat.py): the outbox, the turn through the adapter, and who may talk when.

The outside is the fakes of test_run.py; `Chatty` is the fake agent that also runs the turns and logs them with the roles' starts, in order.
"""
from vataga.dispatch.adapters import serve
from vataga import shipped
import copy
import importlib.util
import json
import os
import sys
import threading
from types import SimpleNamespace
from concurrent.futures import Future
from dataclasses import replace
from pathlib import Path

import pytest

from vataga.agents import protocol
from vataga.engine import adapter_agent, agent_hooks, api, chat, daemon, describe, inbox, run, settings
from vataga.engine.fleet.solo import Solo
from vataga.engine import isolation
from vataga.engine import journal as journal_module
from vataga.engine.journal import Journal


def load(name, file):
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(file))
        sys.modules[name] = module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return sys.modules[name]


fakes = load("engine_test_run_fakes", "test_run.py")
NUMBER, TASK, REPOSITORY, build, drive, engine_step, journal = fakes.NUMBER, fakes.TASK, fakes.REPOSITORY, fakes.build, fakes.drive, fakes.engine_step, fakes.journal
ANSWER = {"protocol": 1, "capabilities": {"isolates": True, "endpoint": False, "mcp": False, "usage": True, "limits": False,
                                          "events": ["before_tool", "after_tool", "prompt"]}, "skills": [], "plugin": 1, "hook_timeout": None, "version": "1"}


class Chatty(fakes.Agent):
    """The fake agent of test_run.py that also runs chat turns: a turn leaves its events in `<root>/<handle>` and replies `echo: <text>`.
    `log` gets `["START", role]` for a role and `["TURN", session, text]` for a turn."""

    def __init__(self, world, script, running, root, log):
        super().__init__(world, script, running)
        self.root, self.log, self.turns, self.chat_polls, self.reply = root, log, [], 0, None

    def start(self, spec, handle=None, env=None, isolate=False):
        with open(self.log, "a") as out:
            out.write(json.dumps(["TURN", spec.resume, spec.prompt] if spec.kind == "chat" else ["START", spec.role]) + "\n")
        if spec.kind != "chat":
            return super().start(spec, handle)
        home = self.root / handle
        home.mkdir(parents=True)
        protocol.append_event(home, {"type": "message", "text": "thinking"})
        protocol.append_event(home, {"type": "message", "text": self.reply or "echo: " + spec.prompt})
        self.done[handle] = {"verdict": "replied", "data": {}, "session": spec.resume, "usage": None}
        self.waiting[handle] = self.chat_polls
        # listed last: a test that waits for the turn to show and then stops it must not have its stop overwritten by the rest of the start
        self.turns.append({"spec": spec, "handle": handle, "env": env, "isolate": isolate})
        return handle

    def home(self, handle):
        return self.root / handle


@pytest.fixture
def hermes(tmp_path, monkeypatch):
    """The chat turns and role starts of the fake agent, in order: returns the log's reader. The adapter answers `describe` as a capable one."""
    log = tmp_path / "chat.log"
    monkeypatch.setattr(describe, "of", lambda *args: ANSWER)
    monkeypatch.setenv("CHAT_LOG", str(log))
    return lambda: [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


def start(tmp_path, script=None, running=0):
    world, agent, engine = build(tmp_path, script or fakes.SCRIPT, running)
    loaded = copy.copy(fakes.LOADED)                                        # the fake agent runs the turns; hermes has a program
    loaded.values = {**loaded.values, "agent.adapter": ("hermes", "machine"), "chat.poll_interval": (0, "machine")}
    engine.loaded = loaded
    agent = engine.agent = Chatty(world, script or fakes.SCRIPT, running, tmp_path / "runs", os.environ["CHAT_LOG"])
    return world, agent, engine


def sessions(tmp_path):
    return [e["session"] for e in journal(tmp_path).read() if e.get("session")]


def handle_of(agent, role):
    return [m["handle"] for m in agent.started if m["role"] == role][-1]


def test_chat_resumes_session_through_adapter(tmp_path, hermes):
    world, agent, engine = start(tmp_path)
    drive(engine, 5)                                        # the worker is done and its session recorded
    found = chat.send(engine, TASK, "what did you do?")
    assert hermes()[1:] == [["TURN", sessions(tmp_path)[-1], "what did you do?"]]
    [turn] = agent.turns
    assert turn["spec"].kind == "chat" and turn["spec"].resume == sessions(tmp_path)[-1] and turn["spec"].prompt == "what did you do?"
    assert turn["spec"].result_schema is None and turn["spec"].verdicts == () and not turn["isolate"]
    assert found["state"] == "replied" and found["reply"] == "echo: what did you do?"
    assert found["ref"] == f"{REPOSITORY}#{NUMBER}" and found["text"] == "what did you do?" and found["error"] is None
    assert chat.get(engine, TASK, found["id"]) == found
    lines = [json.loads(line) for line in (tmp_path / "state" / "chat" / REPOSITORY / f"{NUMBER}.jsonl").read_text().splitlines()]
    assert [(line["id"], line["state"]) for line in lines] == [(found["id"], s) for s in ("queued", "sending", "replied")]
    assert lines[1]["handle"] == turn["handle"]             # the turn's handle is in the outbox before it is read


def test_chat_reply_is_last_message(tmp_path, hermes):
    world, agent, engine = start(tmp_path)
    drive(engine, 5)
    agent.reply = "the last word"
    assert chat.send(engine, TASK, "hi")["reply"] == "the last word"          # an earlier `message` event is not the reply


def test_chat_permission_read_shipped(tmp_path, hermes):
    world, agent, engine = start(tmp_path)
    drive(engine, 5)
    assert fakes.LOADED.value("chat.permission") == "read"
    chat.send(engine, TASK, "hi")
    assert agent.turns[-1]["spec"].permission == "read"
    engine.loaded.values = {**engine.loaded.values, "chat.permission": ("write", "machine")}
    chat.send(engine, TASK, "again")
    assert agent.turns[-1]["spec"].permission == "write"


def test_chat_hooks_apply(tmp_path, hermes, monkeypatch):
    world, agent, engine = start(tmp_path)
    drive(engine, 5)
    entry = agent_hooks.HookEntry("deny-rm", "before_tool", "shell", "gate rm", 5)
    monkeypatch.setattr(agent_hooks, "entries", lambda loaded, repository: {"deny-rm": entry})
    chat.send(engine, TASK, "hi")
    assert agent.turns[-1]["spec"].hooks == (entry,)


def test_chat_spec_tmpdir_is_kept_out_of_the_folder(tmp_path, hermes):
    world, agent, engine = start(tmp_path)
    drive(engine, 5)
    chat.send(engine, TASK, "hi")
    spec = agent.turns[-1]["spec"]
    assert spec.tmpdir == str(adapter_agent.tmp_of(journal_module.state_root(), spec.folder)) and spec.role == "chat"


def test_chat_isolated_on_hermes_refused(tmp_path, hermes, monkeypatch):
    world, agent, engine = start(tmp_path)
    drive(engine, 5)
    monkeypatch.setattr(isolation, "required", lambda *args: True)
    monkeypatch.setattr(isolation, "check", lambda *args, **kw: None)
    monkeypatch.setattr(describe, "of", lambda *args: {**ANSWER, "capabilities": {**ANSWER["capabilities"], "isolates": False}})
    found = chat.send(engine, TASK, "hi")
    assert found["state"] == "failed" and found["error"] == "hermes runs tools outside the isolation boundary" and agent.turns == []


def test_chat_isolated_is_started_isolated(tmp_path, hermes, monkeypatch):
    world, agent, engine = start(tmp_path)
    drive(engine, 5)
    monkeypatch.setattr(isolation, "required", lambda *args: True)
    monkeypatch.setattr(isolation, "check", lambda *args, **kw: None)
    assert chat.send(engine, TASK, "hi")["state"] == "replied" and agent.turns[-1]["isolate"] is True


def test_chat_client_that_is_not_usable_fails_with_its_reason(tmp_path, hermes, monkeypatch):
    world, agent, engine = start(tmp_path)
    drive(engine, 5)
    monkeypatch.setattr(describe, "of", lambda *args: "the engine's interpreter lacks jsonschema")
    found = chat.send(engine, TASK, "hi")
    assert found["state"] == "failed" and found["error"] == "hermes is not usable: the engine's interpreter lacks jsonschema"


def test_chat_turn_stoppable(tmp_path, hermes):
    """The owner's Stop finds a turn through the outbox: `stop_turns` asks the agent to stop its handle, and the turn ends `stopped`."""
    world, agent, engine = start(tmp_path)
    drive(engine, 5)
    agent.chat_polls = 10 ** 6

    def stop(handle, force=False):
        agent.stopped = getattr(agent, "stopped", []) + [(handle, force)]
        agent.done[handle] = {"verdict": "stopped", "data": {}, "session": None, "usage": None}
        agent.waiting[handle] = 0
        return "gone"
    agent.stop = stop
    box = {}
    thread = threading.Thread(target=lambda: box.update(found=chat.send(engine, TASK, "long one")))
    thread.start()
    while not agent.turns:
        thread.join(0.01)
    assert chat.stop_turns(engine, TASK) == ["gone"]
    thread.join(10)
    assert box["found"]["state"] == "failed" and box["found"]["error"] == "stopped"
    assert agent.stopped[-1] == (agent.turns[0]["handle"], False)      # a finished worker's leftovers are stopped too: that call is earlier
    assert chat.stop_turns(engine, TASK) == []          # a settled message is no turn


def test_a_stop_that_lands_while_the_turn_starts_still_stops_it(tmp_path, hermes):
    """The handle is recorded before `agent.start`: a Stop in between reaches a run no state dir holds yet (`gone`). The request is durable, so
    once the start returns the turn is stopped and the message ends `stopped`, never `replied`."""
    world, agent, engine = start(tmp_path)
    drive(engine, 5)
    real = adapter_agent.AdapterAgent(engine.loaded, "hermes", tmp_path / "no-runs")
    stops, live, begin = [], [], agent.start
    agent.chat_polls = 50                                       # the run is still going when the start returns

    def stop(handle, force=False):
        stops.append((handle, len(agent.turns)))
        if agent.turns and agent.waiting[handle] > 0:           # a run that is going: stopping it ends it
            live.append(handle)
            agent.waiting[handle] = 0
        return real.stop(handle, force)

    def start_after_a_stop(spec, handle=None, env=None, isolate=False):
        if spec.kind == "chat":
            inbox.stop_task(engine, TASK)
        return begin(spec, handle, env, isolate)
    agent.stop, agent.start = stop, start_after_a_stop
    found = chat.send(engine, TASK, "long one")
    assert found["state"] == "failed" and found["error"] == "stopped"
    assert stops[0] == (agent.turns[0]["handle"], 0)           # asked before the start: the run was not there
    assert stops[-1] == (agent.turns[0]["handle"], 1)          # and again once it was
    assert live == [agent.turns[0]["handle"]]                  # that second call stopped the run while it was going


def test_stop_after_poll_before_recording_result(tmp_path, hermes):
    world, agent, engine = start(tmp_path)
    drive(engine, 5)
    result = agent.result

    def stop_during_result(handle, **kwargs):
        found = result(handle, **kwargs)
        chat.stop_turns(engine, TASK)
        return found

    agent.result = stop_during_result
    found = chat.send(engine, TASK, "late stop")
    assert (found["state"], found["error"], found["reply"]) == ("failed", "stopped", None)


def test_a_turn_asked_to_stop_is_not_started_after_a_restart(tmp_path, hermes):
    """A `sending` message with its handle and a recorded Stop (the daemon restarted between them) is failed `stopped`, its turn never started."""
    world, agent, engine = start(tmp_path)
    drive(engine, 5)
    box = chat.outbox(engine, TASK)
    box.append({"id": "m1", "text": "again", "state": "queued"})
    box.append({"id": "m1", "state": "sending", "handle": "turn-1"})
    chat.stop_turns(engine, TASK)
    settled = chat.flush(engine, TASK)
    assert [(m["id"], m["state"], m["error"]) for m in settled] == [("m1", "failed", "stopped")]
    assert [e for e in hermes() if e[0] == "TURN"] == [] and agent.turns == []


def test_a_failing_run_is_a_failed_message(tmp_path, hermes):
    world, agent, engine = start(tmp_path)
    drive(engine, 5)
    original = agent.start

    def failing(spec, handle=None, **kw):
        found = original(spec, handle, **kw)
        agent.done[handle] = {"verdict": "failed", "data": {"reason": "exit code 3"}, "session": None, "usage": None}
        return found
    agent.start = failing
    found = chat.send(engine, TASK, "hi")
    assert found["state"] == "failed" and found["error"] == "exit code 3" and found["reply"] is None


class Over:
    """The shipped settings with some values replaced."""

    def __init__(self, values):
        self.values, self.base = values, fakes.LOADED

    def value(self, key, default=None):
        return self.values.get(key, self.base.value(key, default))

    def __getattr__(self, name):
        return getattr(self.base, name)


def test_while_agent_runs_is_queued_then_flushed(tmp_path, hermes):
    world, agent, engine = start(tmp_path)
    drive(engine, 5)
    agent.running = 50
    engine_step(engine)                                     # the reviewer starts
    found = chat.send(engine, TASK, "hello")
    assert found["state"] == "queued" and hermes() == [["START", "worker"], ["START", "reviewer"]]
    assert chat.flush(engine, TASK) == []                 # its agent still runs: nothing is sent
    agent.waiting[handle_of(agent, "reviewer")] = 0
    engine_step(engine)                                     # recovery records the reviewer's result and its session
    settled = chat.flush(engine, TASK)
    assert [m["state"] for m in settled] == ["replied"] and settled[0]["session"] == "s-" + handle_of(agent, "reviewer")
    assert hermes()[-1][1] == "s-" + handle_of(agent, "reviewer")


def test_next_role_waits_for_pending_chat(tmp_path, hermes):
    world, agent, engine = start(tmp_path)
    drive(engine, 5)
    agent.running = 50
    engine_step(engine)                                     # the reviewer starts (it will say no_go)
    assert chat.send(engine, TASK, "wait for me")["state"] == "queued"
    agent.waiting[handle_of(agent, "reviewer")] = 0
    recovered = engine_step(engine)
    assert recovered.result == "no_go" and chat.pending(engine, TASK)        # recovery is never held back by the chat
    assert [e[0] for e in hermes()].count("START") == 2
    started = engine_step(engine)                           # the next worker: the message goes first, with the reviewer's session
    assert started.result == "started"
    log = hermes()
    assert log[-2][0] == "TURN" and log[-1] == ["START", "worker"]
    assert log[-2][1] == "s-" + handle_of(agent, "reviewer") and not chat.pending(engine, TASK)


def test_chat_admitted_during_dispatch_race(tmp_path, hermes):
    world, agent, engine = start(tmp_path)
    drive(engine, 5)                                        # the reviewer is next
    agent.running = 50
    inside, release, task = threading.Event(), threading.Event(), engine.tracker.task

    def slow(number):                                       # called by run.step under the task's lock
        inside.set()
        release.wait(10)
        return task(number)
    engine.tracker.task = slow
    stepping = threading.Thread(target=engine_step, args=(engine,))
    stepping.start()
    assert inside.wait(10)
    sent = []
    talking = threading.Thread(target=lambda: sent.append(chat.send(engine, TASK, "race")))
    talking.start()
    talking.join(0.3)
    assert talking.is_alive() and sent == []                # admitted only under the step lock
    release.set()
    stepping.join(10)
    talking.join(10)
    assert [m["role"] for m in agent.started] == ["worker", "reviewer"]
    assert sent[0]["state"] == "queued" and ["START", "reviewer"] in hermes() and len(hermes()) == 2     # the step decided; the message waits


def test_restart_resends_sending_without_handle(tmp_path, hermes):
    world, agent, engine = start(tmp_path)
    drive(engine, 5)
    box = chat.outbox(engine, TASK)
    box.append({"id": "m1", "text": "again", "state": "queued"})
    box.append({"id": "m1", "state": "sending"})            # the daemon died before the turn's handle was written
    assert chat.pending(engine, TASK)
    settled = chat.flush(engine, TASK)
    assert [(m["id"], m["state"], m["reply"]) for m in settled] == [("m1", "replied", "echo: again")]
    assert len(hermes()) == 2 and chat.flush(engine, TASK) == []


def test_the_send_gate_is_free_while_a_turn_runs(tmp_path, hermes):
    world, agent, engine = start(tmp_path)
    drive(engine, 5)
    agent.chat_polls = 3                                    # the turn runs for a few polls
    held, poll = [], agent.poll

    def polling(handle):
        if handle in agent.waiting and agent.waiting[handle]:
            gate = chat.hold_sends(engine.state)            # the daemon replacing its code takes the gate whole
            held.append(gate is not None)
            if gate:
                gate.close()
        return poll(handle)

    agent.poll = polling
    found = chat.send(engine, TASK, "hi")
    assert found["state"] == "replied" and held and all(held)


def test_a_new_daemon_records_the_reply_of_a_turn_in_flight_once(tmp_path, hermes):
    world, agent, engine = start(tmp_path)
    drive(engine, 5)
    agent.chat_polls = 3
    box = chat.outbox(engine, TASK)
    box.append({"id": "m1", "text": "again", "state": "queued"})
    box.append({"id": "m1", "state": "sending", "handle": "turn-1"})
    agent.start(fakes.agents.spec_of(engine.loaded, REPOSITORY, "chat", "claude:sonnet", tmp_path, "again", None, kind="chat", resume="S"),
                handle="turn-1")                            # the old daemon's turn, still running when it was replaced
    assert [m["state"] for m in chat.flush(engine, TASK)] == ["replied"]
    assert chat.flush(engine, TASK) == [] and [e for e in hermes() if e[0] == "TURN"] == [["TURN", "S", "again"]]
    assert [json.loads(l)["state"] for l in box.path.read_text().splitlines() if json.loads(l)["id"] == "m1"].count("replied") == 1


def test_restart_reads_running_turn_not_resend(tmp_path, hermes):
    world, agent, engine = start(tmp_path)
    drive(engine, 5)
    agent.chat_polls = 2                                    # the turn started by the old daemon is still running
    box = chat.outbox(engine, TASK)
    box.append({"id": "m1", "text": "again", "state": "queued"})
    box.append({"id": "m1", "state": "sending", "handle": "turn-1"})
    agent.start(fakes.agents.spec_of(engine.loaded, REPOSITORY, "chat", "claude:sonnet", tmp_path, "again", None, kind="chat", resume="S"),
                handle="turn-1")
    assert chat.resuming(engine, TASK)
    settled = chat.flush(engine, TASK)
    assert [(m["id"], m["state"], m["reply"]) for m in settled] == [("m1", "replied", "echo: again")]
    assert [e for e in hermes() if e[0] == "TURN"] == [["TURN", "S", "again"]]          # started once, by the old daemon


def test_no_session_409(tmp_path, hermes):
    world, agent, engine = start(tmp_path)
    with pytest.raises(chat.NoSessionYet, match="no agent session yet"):
        chat.send(engine, TASK, "anyone?")
    drive(engine, 3)                                        # steps of the engine, no role yet
    with pytest.raises(chat.NoSessionYet):
        chat.send(engine, TASK, "anyone?")
    assert not (tmp_path / "state" / "chat").exists() and hermes() == []
    server = type("S", (), {"daemon": type("D", (), {"engines": lambda self: {REPOSITORY: engine}})()})()
    status, body = api.post_chat(server, {}, {}, json.dumps({"ref": f"{REPOSITORY}#{NUMBER}", "text": "anyone?"}).encode())
    assert (status, body) == (409, {"error": "no agent session yet"})


def test_first_agent_running_queues_then_uses_its_session(tmp_path, hermes):
    world, agent, engine = start(tmp_path)
    agent.running = 50
    drive(engine, 5)                                        # the first worker runs: no session yet
    assert sessions(tmp_path) == []
    found = chat.send(engine, TASK, "first words")
    assert found["state"] == "queued"
    agent.waiting[handle_of(agent, "worker")] = 0
    engine_step(engine)                                     # recovery records the worker's session
    assert chat.get(engine, TASK, found["id"])["state"] == "queued"
    settled = chat.flush(engine, TASK)
    assert settled[0]["state"] == "replied" and settled[0]["session"] == sessions(tmp_path)[0]
    assert hermes()[-1][1] == sessions(tmp_path)[0]


def test_step_without_session_fails_queued_message(tmp_path, hermes):
    world, agent, engine = start(tmp_path)
    agent.running = 50
    drive(engine, 5)
    found = chat.send(engine, TASK, "first words")
    agent.done[handle_of(agent, "worker")]["session"] = None        # the agent ended without naming a session
    agent.waiting[handle_of(agent, "worker")] = 0
    engine_step(engine)
    assert sessions(tmp_path) == []
    settled = chat.flush(engine, TASK)
    assert [(m["state"], m["error"]) for m in settled] == [("failed", "no agent session")]
    assert chat.get(engine, TASK, found["id"])["state"] == "failed" and hermes() == [["START", "worker"]]


def test_reply_session_equals_journal_session(tmp_path, hermes):
    world, agent, engine = start(tmp_path)
    drive(engine, 5)
    found = chat.send(engine, TASK, "which session?")
    assert found["session"] == sessions(tmp_path)[-1] == "s-" + handle_of(agent, "worker")


def test_the_daemon_flushes_after_a_step_and_at_start(tmp_path, hermes):
    world, agent, engine = start(tmp_path)
    drive(engine, 5)
    box = chat.outbox(engine, TASK)
    box.append({"id": "m1", "text": "left behind", "state": "queued"})
    submitted = []
    pool = SimpleNamespace(submit=lambda f, *a: submitted.append((f, a)) or Future())
    core = SimpleNamespace(state=engine.state, pulled={REPOSITORY}, chatting={}, chat_wait={}, pool=pool, exit_code=None, log=print,
                           holds_for_update=lambda: False, free_for=lambda repository: 1, engine=lambda repository: engine,
                           loaded_of=lambda repository: engine.loaded, harvest_chats=lambda: None)
    core.flush_chat = lambda ref: serve.Core.flush_chat(core, ref)
    serve.Core.look_for_chats(core)          # what a start does
    serve.Core.flush_chats(core, 0.0)
    assert submitted == [(chat.flush, (engine, TASK))]
    assert list(core.chatting) == [TASK.text()]


def test_chat_send_key_refused(tmp_path):
    machine = tmp_path / "machine.toml"
    machine.write_text("")
    (tmp_path / "engine.toml").write_text('[agents.hermes]\nchat_send = "hermes --resume {session} {text}"\n')
    with pytest.raises(settings.SettingsError, match="agents.hermes.chat_send is gone.*agents.<a>.program"):
        settings.load(None, machine_file=machine, shipped=shipped.DIR)


def test_finished_but_unrecovered_role_keeps_the_message_queued(tmp_path, hermes):
    world, agent, engine = start(tmp_path)
    agent.running = 50
    drive(engine, 5)
    found = chat.send(engine, TASK, "first words")
    agent.running = 0                                       # the agent ended while nobody recovered it
    agent.waiting[handle_of(agent, "worker")] = 0
    assert chat.flush(engine, TASK) == []
    assert chat.get(engine, TASK, found["id"])["state"] == "queued"
    engine_step(engine)                                     # recovery records the session
    assert chat.flush(engine, TASK)[0]["session"] == sessions(tmp_path)[0]


def server_of(engine):
    asked = []
    daemon_ = type("D", (), {"engines": lambda self: {REPOSITORY: engine}, "ask_chat": lambda self, ref: asked.append(ref)})()
    return type("S", (), {"daemon": daemon_, "asked": asked})()


def post(engine, **body):
    """The API inside the daemon only admits the message and asks the daemon's loop to send it (`chat.flush` stands for the loop)."""
    server = server_of(engine)
    status, found = api.post_chat(server, {}, {}, json.dumps({"ref": f"{REPOSITORY}#{NUMBER}", "text": "hi", **body}).encode())
    if status == 202 and server.asked:
        chat.flush(engine, TASK)
        return 200, chat.get(engine, TASK, found["id"])
    return status, found


def recorded(tmp_path):
    """`[(index, session)]` of the journal's entries that hold a session."""
    return [(index, e["session"]) for index, e in enumerate(journal(tmp_path).read()) if e.get("session")]


def test_an_earlier_session_is_chatted_by_its_entry(tmp_path, hermes):
    world, agent, engine = start(tmp_path)
    drive(engine, 7)                                        # worker, reviewer, and more
    (first, earlier), (_, latest) = recorded(tmp_path)[0], recorded(tmp_path)[-1]
    assert earlier != latest
    found = chat.send(engine, TASK, "why?", entry=first)
    assert (found["state"], found["session"]) == ("replied", earlier) and hermes()[-1][1] == earlier
    assert chat.send(engine, TASK, "and now?")["session"] == latest                     # no entry: the last one


def test_a_reviewer_session_is_reached_after_a_later_role(tmp_path, hermes):
    world, agent, engine = start(tmp_path)
    drive(engine, 13)
    while chat.running(engine, TASK):
        engine_step(engine)                                 # recover the running role: chat is sent at once
    roles = [e.get("step") for e in journal(tmp_path).read() if e.get("session")]
    assert roles.index("reviewer") < len(roles) - 1        # a later role has a session too
    index, session = next(pair for pair in recorded(tmp_path) if journal(tmp_path).read()[pair[0]]["step"] == "reviewer")
    status, body = post(engine, entry=index)
    assert (status, body["session"]) == (200, session)


@pytest.mark.parametrize("entry", [0, -1, 999])
def test_a_bad_entry_is_409(tmp_path, hermes, entry):
    world, agent, engine = start(tmp_path)
    drive(engine, 5)
    assert post(engine, entry=entry) == (409, {"error": f"no agent session is recorded at entry {entry}"})
    assert not (tmp_path / "state" / "chat").exists() and len(hermes()) == 1


@pytest.mark.parametrize("entry", ["3", 1.5, True])
def test_an_entry_that_is_no_integer_is_400(tmp_path, hermes, entry):
    world, agent, engine = start(tmp_path)
    drive(engine, 5)
    assert post(engine, entry=entry) == (400, {"error": "expected {ref, text, entry?, machine?}"})


def test_a_queued_message_keeps_its_entry(tmp_path, hermes):
    world, agent, engine = start(tmp_path)
    drive(engine, 5)
    [(first, earlier)] = recorded(tmp_path)[:1]
    agent.running = 50
    engine_step(engine)                                     # the reviewer starts
    with pytest.raises(inbox.AnswerError, match="no agent session is recorded at entry 999"):
        chat.send(engine, TASK, "bad", entry=999)           # refused at once, busy or not
    assert chat.send(engine, TASK, "later", entry=first)["state"] == "queued"
    agent.waiting[handle_of(agent, "reviewer")] = 0
    engine_step(engine)                                     # recovery records a newer session
    assert [(m["state"], m["session"]) for m in chat.flush(engine, TASK)] == [("replied", earlier)]


def test_a_chat_turn_of_a_newer_release_waits_with_a_notice(tmp_path, hermes):
    world, agent, engine = start(tmp_path)
    drive(engine, 5)
    box = chat.outbox(engine, TASK)
    box.append({"id": "m1", "text": "again", "state": "queued"})
    box.append({"id": "m1", "state": "sending", "handle": "turn-1"})
    box.append({"id": "m2", "text": "later", "state": "queued"})
    home = agent.home("turn-1")
    home.mkdir(parents=True)
    (home / "agent.json").write_text(json.dumps({"format": run.processes.FORMAT + 1}))
    started = len([e for e in hermes() if e[0] == "START"])
    assert chat.flush(engine, TASK) == []
    assert [m["state"] for m in chat.fold(box.read()).values()] == ["sending", "queued"]
    notices = Journal(REPOSITORY, 0, engine.state)
    ask = inbox.open_ask_of(notices.read(), run.NEWER_RUNS_TOKEN, run.NEWER_RUNS)
    assert ask["asked"] == run.NEWER_RUNS and ask["handles"] == ["turn-1"]
    daemon.close_newer(engine)
    assert inbox.open_ask_of(notices.read(), run.NEWER_RUNS_TOKEN, run.NEWER_RUNS) == ask
    engine_step(engine)
    assert len([e for e in hermes() if e[0] == "START"]) == started and [e for e in hermes() if e[0] == "TURN"] == []


def test_a_task_waiting_on_a_newer_chat_turn_writes_nothing_while_it_waits(tmp_path, hermes):
    world, agent, engine = start(tmp_path)
    drive(engine, 5)
    box = chat.outbox(engine, TASK)
    box.append({"id": "m1", "text": "again", "state": "queued"})
    box.append({"id": "m1", "state": "sending", "handle": "turn-1"})
    home = agent.home("turn-1")
    home.mkdir(parents=True)
    (home / "agent.json").write_text(json.dumps({"format": run.processes.FORMAT + 1}))
    drive(engine, 2)                                        # the first steps write the notice
    before = (Journal(REPOSITORY, NUMBER, engine.state).read(), Journal(REPOSITORY, 0, engine.state).read())
    engine_step(engine)
    engine_step(engine)
    assert (Journal(REPOSITORY, NUMBER, engine.state).read(), Journal(REPOSITORY, 0, engine.state).read()) == before


def test_the_newer_notice_closes_once_no_chat_turn_waits_on_a_newer_run(tmp_path, hermes):
    world, agent, engine = start(tmp_path)
    drive(engine, 5)
    box = chat.outbox(engine, TASK)
    box.append({"id": "m1", "text": "again", "state": "queued"})
    box.append({"id": "m1", "state": "sending", "handle": "turn-1"})
    home = agent.home("turn-1")
    home.mkdir(parents=True)
    (home / "agent.json").write_text(json.dumps({"format": run.processes.FORMAT + 1}))
    chat.flush(engine, TASK)
    box.append({"id": "m1", "state": "failed", "error": "gone"})
    daemon.close_newer(engine)
    assert inbox.open_ask_of(Journal(REPOSITORY, 0, engine.state).read(), run.NEWER_RUNS_TOKEN, run.NEWER_RUNS) is None


@pytest.mark.parametrize("exception", [inbox.NoSession(), inbox.AnswerError("bad entry")])
def test_stop_wins_when_chat_target_fails(tmp_path, hermes, monkeypatch, exception):
    world, agent, engine = start(tmp_path)
    drive(engine, 5)
    box = chat.outbox(engine, TASK)
    box.append({"id": "m1", "text": "hello", "state": "sending", "handle": "turn-1"})

    def target(*args):
        chat.stop_turns(engine, TASK)
        raise exception

    monkeypatch.setattr(inbox, "chat_target", target)
    [found] = chat.flush(engine, TASK)
    assert (found["state"], found["error"]) == ("failed", "stopped")
    assert agent.turns == []
