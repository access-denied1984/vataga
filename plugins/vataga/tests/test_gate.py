"""The vataga plugin's gate for Hermes (C6): the hooks asking the adapter's socket, the late session env, `engine setup`."""
import argparse
import ast
import importlib.util
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

PLUGIN = Path(__file__).resolve().parent.parent
ROOT = PLUGIN.parent.parent


@pytest.fixture
def engine():
    """The engine's `vataga` package: under pytest the plugin's own folder can stand in for that name (see test_plugin_api)."""
    with mock.patch.object(sys, "path", [str(ROOT), *sys.path]), mock.patch.dict(sys.modules):
        for name in [n for n in sys.modules if n == "vataga" or n.startswith("vataga.")]:
            del sys.modules[name]
        import vataga
        assert Path(vataga.__file__).resolve().parent == ROOT / "vataga"
        yield vataga


def load(name, file, **env):
    spec = importlib.util.spec_from_file_location(name, PLUGIN / file)
    module = importlib.util.module_from_spec(spec)
    old = {k: os.environ.get(k) for k in env}
    os.environ.update(env)
    try:
        spec.loader.exec_module(module)
    finally:
        for k, v in old.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
    return module


class Ctx:
    """What `register(ctx)` receives from Hermes: hooks by name and the session env registrations."""
    def __init__(self):
        self.hooks, self.envs = {}, []

    def register_hook(self, name, fn):
        self.hooks[name] = fn

    def register_telegram_handler(self, factory):
        pass

    def register_session_env(self, names, resolver):
        entry = SimpleNamespace(names=list(names), resolver=resolver, disposed=0)
        self.envs.append(entry)
        return lambda: setattr(entry, "disposed", entry.disposed + 1)   # recorded: a plain callable


class Adapter:
    """A socket server standing for the adapter: `answer(request)` is the reply (None: no reply at all)."""
    def __init__(self, folder, answer):
        self.path, self.seen, self.answer = tempfile.mktemp(prefix="adapter-", suffix=".sock", dir=folder), [], answer
        self.server = socket.socket(socket.AF_UNIX)
        self.server.bind(self.path)
        self.server.listen(8)
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            threading.Thread(target=self.handle, args=(conn,), daemon=True).start()

    def handle(self, conn):
        with conn:
            request = json.loads(conn.makefile().readline())
            self.seen.append(request)
            reply = self.answer(request)
            if reply is not None:
                conn.sendall((reply if isinstance(reply, str) else json.dumps(reply)).encode() + b"\n")
            else:
                time.sleep(3)

    def close(self):
        try:
            self.server.shutdown(socket.SHUT_RDWR)      # wakes the blocked accept: a bare close would leave the socket listening
        except OSError:
            pass
        self.server.close()


@pytest.fixture
def world():
    folder = Path(tempfile.mkdtemp(prefix="g"))
    ctx = Ctx()
    load("vataga_plugin", "__init__.py").register(ctx)
    gate = ctx.hooks["pre_tool_call"].__globals__       # the gate module the plugin loaded
    gate["SESSIONS"] = folder / "sessions"
    gate["SESSIONS"].mkdir()
    gate = SimpleNamespace(SESSIONS=gate["SESSIONS"])
    adapters = []

    def adapter(answer, session="S", hook_wait=5, env_names=("TOOL_VAR",)):
        found = Adapter(folder, answer)
        adapters.append(found)
        (gate.SESSIONS / session).write_text(json.dumps(
            {"socket": found.path, "hook_wait": hook_wait, "env_names": list(env_names), "plugin": 1}))
        return found
    yield SimpleNamespace(gate=gate, ctx=ctx, adapter=adapter, folder=folder)
    for found in adapters:
        found.close()


def pre(world, session="S", tool="terminal", args=None):
    return world.ctx.hooks["pre_tool_call"](tool_name=tool, args=args or {"command": "ls"}, session_id=session, task_id=session)


def post(world, result="out", session="S"):
    return world.ctx.hooks["transform_tool_result"](tool_name="terminal", args={"command": "ls"}, result=result, session_id=session)


def test_foreign_session_untouched(world):
    found = world.adapter(lambda r: {"action": "block", "message": "no"}, session="mine")
    assert pre(world, session="theirs") is None
    assert post(world, session="theirs") is None
    assert world.ctx.envs == []
    assert found.seen == []


def test_block_on_deny(world):
    found = world.adapter(lambda r: {"action": "block", "message": "nope"})
    assert pre(world) == {"action": "block", "message": "nope"}
    assert found.seen[0] == {"op": "before_tool", "session_id": "S", "tool": "terminal", "args": {"command": "ls"}}


def test_allow_is_none(world):
    world.adapter(lambda r: {"action": "allow"})
    assert pre(world) is None


def test_block_on_timeout(world):
    world.adapter(lambda r: None, hook_wait=0.3)
    start = time.monotonic()
    answer = pre(world)
    assert answer["action"] == "block" and answer["message"]
    assert time.monotonic() - start < 2


def test_block_on_exception(world):
    found = world.adapter(lambda r: {"action": "allow"})
    found.close()                                   # nobody listens
    assert pre(world)["action"] == "block"
    world.adapter(lambda r: "not json", session="G")
    assert pre(world, session="G")["action"] == "block"
    world.adapter(lambda r: {"unexpected": 1}, session="H")
    assert pre(world, session="H")["action"] == "block"


def test_after_tool_rewrites(world):
    found = world.adapter(lambda r: {"output": "changed"})
    assert post(world, result="raw") == "changed"
    assert found.seen[0] == {"op": "after_tool", "session_id": "S", "tool": "terminal", "args": {"command": "ls"}, "result": "raw"}
    world.adapter(lambda r: {"output": None}, session="K")
    assert post(world, session="K") is None


def test_after_tool_failure_blocks(world):
    world.adapter(lambda r: None, hook_wait=0.3)
    assert post(world) == "blocked: hook failed"
    world.adapter(lambda r: "garbage", session="G")
    assert post(world, session="G") == "blocked: hook failed"
    world.adapter(lambda r: {"output": 5}, session="N")
    assert post(world, session="N") == "blocked: hook failed"


def test_subagent_gated(world):
    world.adapter(lambda r: {"action": "block", "message": "child no"}, session="P")
    start = world.ctx.hooks["subagent_start"]
    start(parent_session_id="P", child_session_id="C", child_goal="x")
    assert (world.gate.SESSIONS / "C").read_text() == (world.gate.SESSIONS / "P").read_text()
    assert pre(world, session="C") == {"action": "block", "message": "child no"}
    start(parent_session_id="stranger", child_session_id="D")
    assert not (world.gate.SESSIONS / "D").exists()
    assert pre(world, session="D") is None


def test_session_env_registered_late(world):
    found = world.adapter(lambda r: {"env": {"TOOL_VAR": "v"}} if r["op"] == "env" else {"action": "allow"})
    assert world.ctx.envs == []
    pre(world)
    assert len(world.ctx.envs) == 1 and world.ctx.envs[0].names == ["TOOL_VAR"]
    pre(world)
    assert len(world.ctx.envs) == 1
    assert world.ctx.envs[0].resolver("S") == {"TOOL_VAR": "v"}
    assert {"op": "env", "session_id": "S"} in found.seen
    assert world.ctx.envs[0].resolver("other") in ({}, None)
    (world.gate.SESSIONS / "S").unlink()
    assert pre(world) is None
    assert world.ctx.envs[0].disposed == 1
    assert world.ctx.envs[0].resolver("S") in ({}, None)


def test_session_env_resolver_failure_gives_nothing(world):
    found = world.adapter(lambda r: {"action": "allow"})
    pre(world)
    found.close()
    assert world.ctx.envs[0].resolver("S") in ({}, None)


def test_sessions_root_ignores_xdg(tmp_path, engine):
    a = load("gate_a", "gate.py", XDG_STATE_HOME=str(tmp_path / "a"))
    b = load("gate_b", "gate.py", XDG_STATE_HOME=str(tmp_path / "b"))
    assert a.SESSIONS == b.SESSIONS == Path.home() / ".local" / "state" / "vataga" / "hermes-sessions"
    from vataga.engine import processes
    assert a.SESSIONS == processes.STATE.parent / "hermes-sessions"


def test_session_id_cannot_leave_the_folder(world):
    (world.folder / "secret").write_text("{}")
    assert pre(world, session="../secret") is None


def test_plugin_stdlib_only():
    for name in ("gate.py", "__init__.py"):
        tree = ast.parse((PLUGIN / name).read_text())
        # gate.py: every import; __init__.py: the module's own (its `telegram` import is inside a function the gateway's environment runs)
        for node in (ast.walk(tree) if name == "gate.py" else tree.body):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module] if isinstance(node, ast.ImportFrom) and node.level == 0 else []
            for found in names:
                assert found.split(".")[0] in sys.stdlib_module_names, (name, found)


# --- engine setup ---

@pytest.fixture
def setup(tmp_path, monkeypatch, engine):
    from vataga import cli
    calls = []
    timeouts = {}

    def run(argv, **kw):
        calls.append(argv)
        if argv[3:5] == ["config", "get"]:
            if timeouts.get(argv[2]) == "unset":
                return subprocess.CompletedProcess(argv, 1, "", "Config key not set: plugins.hook_callback_timeout\n")
            return subprocess.CompletedProcess(argv, 0, f"{timeouts.get(argv[2], 30)}\n", "")
        return subprocess.CompletedProcess(argv, 0, "", "")
    monkeypatch.setattr(subprocess, "run", run)
    config = tmp_path / "engine.toml"

    def go(text=""):
        config.write_text(text)
        return cli.run_engine_setup(argparse.Namespace(config=str(tmp_path / "machine.toml"), host="hermes"))
    return SimpleNamespace(go=go, calls=calls, timeouts=timeouts, config=config)


def test_setup_enables_plugin_in_mapped_profiles(setup):
    assert setup.go('[agents.hermes.profiles]\nclaude = "alpha"\ncodex = "beta"\n') == 0
    enabled = [c for c in setup.calls if c[3:] == ["plugins", "enable", "vataga"]]
    assert [c[2] for c in enabled] == ["alpha", "beta"]
    assert enabled[0][:2] == ["hermes", "-p"]
    assert 'via = "hermes"' in setup.config.read_text()


def test_setup_enables_plugin_when_telegram_via_set(setup, capsys):
    assert setup.go('[telegram]\nvia = "bot"\n') == 0
    assert any(c[3:] == ["plugins", "enable", "vataga"] for c in setup.calls)
    assert 'via = "bot"' in setup.config.read_text()


def test_setup_refuses_hook_wait_over_hermes_timeout(setup, capsys):
    setup.timeouts["alpha"] = 20
    assert setup.go('[agents]\nhook_wait = 20\n[agents.hermes.profiles]\nclaude = "alpha"\ncodex = "beta"\n') == 1
    error = capsys.readouterr().err
    assert "alpha" in error and "agents.hook_wait" in error and "20" in error and "plugins.hook_callback_timeout" in error
    assert "beta" not in error
    assert "via" not in setup.config.read_text()


def test_setup_unset_hermes_timeout_means_default(setup, capsys):
    setup.timeouts["alpha"] = "unset"
    assert setup.go('[agents]\nhook_wait = 20\n[agents.hermes.profiles]\nclaude = "alpha"\n') == 0
    setup.timeouts["alpha"] = "unset"
    assert setup.go('[agents]\nhook_wait = 30\n[agents.hermes.profiles]\nclaude = "alpha"\n') == 1
    assert "alpha" in capsys.readouterr().err


def test_hook_wait_shipped_value(engine):
    from vataga import shipped
    from vataga.engine import settings
    assert settings.load(None, "/nonexistent/machine.toml", shipped=shipped.DIR).value("agents.hook_wait") == 20
