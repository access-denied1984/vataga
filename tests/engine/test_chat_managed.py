"""A chat turn with a session that ran on a managed provider (vataga/engine/chat.py `turn`): the model is started and held while the turn
runs, the turn counts as use, and a paused provider or a keyed one inside isolation refuses. The runtime is a fake registered in `RUNTIMES`."""
import importlib.util
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from vataga.agents.protocol import Endpoint
from vataga.engine import chat, describe, isolation, run, runtimes
from vataga.engine.agent import RUNNING, AgentError
from vataga.engine.runtimes import Failed, Ready, RuntimeState


def load(name, file):
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(file))
        sys.modules[name] = module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return sys.modules[name]


chats = load("engine_test_chat_fakes", "test_chat.py")
hermes = chats.hermes
NOW = datetime(2026, 12, 15, tzinfo=timezone.utc)
URL = "http://127.0.0.1:9"
DEAD = 2 ** 22 + 12345          # above the largest pid Linux gives
CAPABLE = {**chats.ANSWER, "capabilities": {**chats.ANSWER["capabilities"], "endpoint": True}}


class FakeRuntime:
    """Stands for `system`: `ensure` answers `outcome` and leaves the state file as the real one does when it is ready."""
    name = "system"
    can = frozenset({"window", "slots", "port", "idle_unload", "unload", "pause"})
    needs, refuses = (), ()

    def __init__(self):
        self.ensured, self.unloaded, self.outcome, self.during = [], [], Ready(URL, "q", 1.0), None

    def check(self, loaded, provider, state):
        found = runtimes.read(state, provider)
        return RuntimeState(found["state"], found["url"], None, "2026-12-15T00:00:00+00:00")

    def ensure(self, loaded, provider, state, deadline):
        self.ensured.append((provider, deadline))
        if self.during:
            self.during(state, provider)
        if isinstance(self.outcome, Ready):
            runtimes.update(state, provider, lambda found: {**found, "state": "ready", "url": self.outcome.url})
        return self.outcome

    def unload(self, loaded, provider, state):
        self.unloaded.append(provider)


class Led(chats.Chatty):
    """`Chatty` whose turn leaves the record of its leader process (`agent.json`); `during(handle)` runs at each look at a running turn."""
    leader = os.getpid()
    during = at_start = refusal = None

    def start(self, spec, handle=None, env=None, isolate=False):
        if spec.kind == "chat":
            if self.at_start:
                self.at_start(handle)
            if self.refusal:
                raise AgentError(self.refusal)
        super().start(spec, handle, env, isolate)
        if spec.kind == "chat":
            (self.root / handle / "agent.json").write_text(json.dumps({"pid": self.leader}))
        return handle

    def poll(self, handle):
        found = super().poll(handle)
        if found == RUNNING and self.during and (self.root / handle).exists():
            self.during(handle)
        return found


@pytest.fixture
def fake(monkeypatch):
    found = FakeRuntime()
    monkeypatch.setitem(runtimes.RUNTIMES, "system", found)
    return found


def configure(engine, **values):
    engine.loaded.segments = {**engine.loaded.segments, **{key: tuple(key.split(".")) for key in values}}
    engine.loaded.values = {**engine.loaded.values, **{key: (value, "machine") for key, value in values.items()}}


@pytest.fixture
def managed(tmp_path, hermes, fake, monkeypatch):
    """A chat with a claude session, on a provider that is managed from now on: `(engine, agent)`."""
    world, agent, engine = chats.start(tmp_path)
    agent = engine.agent = Led(world, {}, 0, agent.root, agent.log)
    engine.now = lambda: NOW
    agent.chat_polls = 1                    # one look finds the turn running
    configure(engine, **{"providers.claude.kind": "local", "providers.claude.runtime": "system"})
    monkeypatch.setattr(describe, "of", lambda *args: CAPABLE)
    return engine, agent


def send_turn(engine, stopped=lambda: False):
    reply, error = chat.turn(engine, "claude:sonnet", "session", None, "hi",
                             isolate=isolation.required(engine.loaded, engine.repository), stopped=stopped)
    return {"state": "failed" if error else "replied", "reply": reply, "error": error}


def state_of(tmp_path):
    return runtimes.read(tmp_path / "state", "claude")


def held(tmp_path):
    found = state_of(tmp_path)
    return list(found["starting"]), found["using"]


def isolate(monkeypatch):
    monkeypatch.setattr(isolation, "required", lambda *args: True)
    monkeypatch.setattr(isolation, "check", lambda *args, **kw: None)


def test_chat_ensures_model(tmp_path, managed, fake):
    engine, agent = managed
    configure(engine, **{"providers.claude.key_file": "~/key"})
    found = send_turn(engine)
    assert found["state"] == "replied" and found["reply"] == "echo: hi"
    [(provider, deadline)] = fake.ensured
    limit = timedelta(seconds=engine.loaded.provider_value("claude", "start_timeout"))
    assert provider == "claude" and deadline == NOW + limit
    assert agent.turns[-1]["spec"].endpoint == Endpoint(URL, str(Path("~/key").expanduser()))


def test_chat_holds_starting_then_using(tmp_path, managed, fake):
    engine, agent = managed
    seen = {}
    fake.during = lambda state, provider: seen.update(ensure=held(tmp_path))
    agent.at_start = lambda handle: seen.update(start=held(tmp_path))
    agent.during = lambda handle: seen.update(running=held(tmp_path), handle=handle)
    agent.leader = os.getppid()             # alive, and not the pid of the process that waits for the turn
    send_turn(engine)
    handle = seen["handle"]
    assert seen["ensure"] == ([handle], {}) and seen["start"] == ([handle], {})
    starting, using = seen["running"]
    assert starting == [] and list(using) == [handle] and using[handle]["pid"] == agent.leader and using[handle]["since"]
    assert held(tmp_path) == ([], {})


def test_long_chat_not_unloaded_after_start_timeout(tmp_path, managed, fake):
    engine, agent = managed
    loaded, state, seen = engine.loaded, tmp_path / "state", []
    later = NOW + timedelta(seconds=loaded.provider_value("claude", "start_timeout")
                                                   + loaded.provider_value("claude", "idle_unload") + 1)

    def look(handle):
        runtimes.update(state, "claude", lambda found: found, loaded, later)        # the next writer, long after the start
        runtimes.tend(loaded, state, "claude", later, os.getpid(), 1.0, lambda: 0, seen.append)
        seen.append(list(state_of(tmp_path)["using"]) == [handle])

    agent.during = look
    send_turn(engine)
    assert seen == [True] and fake.unloaded == []


def test_using_dropped_when_pid_gone(tmp_path, managed, fake):
    """A chat whose daemon and adapter died leaves its entry behind: it holds neither the model nor a slot."""
    engine, _ = managed
    state = tmp_path / "state"
    old = (NOW - timedelta(days=1)).isoformat()
    path = state / runtimes.DIR / "claude.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"state": "ready", "url": URL, "ready_at": old, "using": {"gone": {"since": old, "pid": DEAD}}}))
    assert runtimes.quiet(state, "claude", 0)
    assert runtimes.reserve(engine.loaded, state, "claude", "next", 0)
    assert state_of(tmp_path)["using"] == {}


def test_a_running_chat_takes_a_slot(tmp_path, managed, fake):
    engine, agent = managed
    state, seen = tmp_path / "state", []

    def look(handle):
        seen.append(runtimes.reserve(engine.loaded, state, "claude", "role", 0))
        from vataga.engine import providers
        context = providers.KindContext(state, None, False)
        seen.append(providers.managed_verdict(engine.loaded, "claude", NOW, context)[:2])

    agent.during = look
    send_turn(engine)
    assert seen == [False, (False, "all 1 slots in use")]
    assert runtimes.reserve(engine.loaded, state, "claude", "role", 0)


def test_chat_sets_last_use(tmp_path, managed, fake):
    engine, agent = managed
    send_turn(engine)
    assert datetime.fromisoformat(state_of(tmp_path)["last_use"]) == NOW


def test_chat_paused_refused(tmp_path, managed, fake):
    engine, agent = managed
    configure(engine, **{"providers.claude.paused_until": "always"})
    found = send_turn(engine)
    assert found["state"] == "failed" and found["error"] == "claude is paused by the owner"
    assert fake.ensured == [] and agent.turns == [] and held(tmp_path) == ([], {})


def test_chat_keyed_isolated_refused(tmp_path, managed, fake, monkeypatch):
    engine, agent = managed
    configure(engine, **{"providers.claude.key_file": "~/key"})
    isolate(monkeypatch)
    found = send_turn(engine)
    assert found["state"] == "failed" and found["error"] == run.KEYED_LOCAL_REASON
    assert fake.ensured == [] and agent.turns == []


def test_chat_on_a_model_that_does_not_start_fails_with_the_reason(tmp_path, managed, fake):
    engine, agent = managed
    fake.outcome = Failed("model file not found: x", 0.1)
    found = send_turn(engine)
    assert found["state"] == "failed" and found["error"] == "model start failed: model file not found: x"
    assert agent.turns == [] and held(tmp_path) == ([], {}) and state_of(tmp_path)["last_use"] is None


def test_a_stop_while_the_model_starts_starts_no_turn(tmp_path, managed, fake):
    engine, agent = managed
    stopped = []
    fake.during = lambda state, provider: stopped.append(True)
    found = send_turn(engine, stopped=lambda: bool(stopped))
    assert found["state"] == "failed" and found["error"] == chat.STOPPED
    assert agent.turns == [] and held(tmp_path) == ([], {})


def test_a_turn_that_cannot_start_holds_nothing(tmp_path, managed, fake):
    engine, agent = managed
    agent.refusal = "no program"
    found = send_turn(engine)
    assert found["state"] == "failed" and found["error"] == "no program" and held(tmp_path) == ([], {})


def test_a_turn_read_after_a_restart_holds_the_model_until_it_ends(tmp_path, managed, fake):
    engine, agent = managed
    seen = []
    agent.done["h"] = {"verdict": "replied", "data": {}, "session": "s", "usage": None}
    agent.waiting["h"] = 2
    (agent.root / "h").mkdir(parents=True)
    (agent.root / "h" / "agent.json").write_text(json.dumps({"pid": os.getpid()}))
    agent.during = lambda handle: seen.append(list(state_of(tmp_path)["using"]))
    reply, error = chat.turn(engine, "claude:sonnet", "s", None, "hi", handle="h")
    assert error is None and fake.ensured == [] and seen[-1] == ["h"]
    assert held(tmp_path) == ([], {}) and state_of(tmp_path)["last_use"]


def test_chat_on_another_provider_leaves_no_runtime_state(tmp_path, hermes, fake):
    world, agent, engine = chats.start(tmp_path)
    assert send_turn(engine)["state"] == "replied"
    assert fake.ensured == [] and agent.turns[-1]["spec"].endpoint is None and not (tmp_path / "state" / runtimes.DIR).exists()


def test_slow_adapter_start_keeps_reservation(tmp_path, managed):
    engine, agent = managed
    seen = []
    def during(handle):
        later = datetime.now(timezone.utc) + timedelta(days=1)
        runtimes.update(tmp_path / "state", "claude", lambda found: found, engine.loaded, later)
        seen.append(held(tmp_path)[0] == [handle])
    agent.at_start = during
    send_turn(engine)
    assert seen == [True]


def test_touch_failure_releases_reservation(tmp_path, managed, monkeypatch):
    engine, _ = managed
    def fail(*args):
        raise OSError("unavailable")
    monkeypatch.setattr(runtimes, "touch", fail)
    send_turn(engine)
    assert held(tmp_path) == ([], {})


def test_dead_starting_pid_is_quiet(tmp_path, managed):
    state = tmp_path / "state"
    runtimes.update(state, "claude", lambda found: {**found, "state": "ready", "starting": {"dead": {"since": NOW.isoformat(), "pid": DEAD}}})
    assert runtimes.quiet(state, "claude", 0)


def test_dead_starting_pid_takes_no_slot():
    """An entry without a pid still counts: only its age ends it."""
    since = NOW.isoformat()
    assert runtimes.taken({"starting": {"dead": {"since": since, "pid": DEAD}}, "using": {}}, 0) == 0
    assert runtimes.taken({"starting": {"role": {"since": since}}, "using": {}}, 0) == 1
