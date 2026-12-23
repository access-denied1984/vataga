"""`AdapterAgent` over the fake adapter program (fixtures/adapter_fake.py); every secret is synthetic."""
import json
import os
import signal
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from tests.agents.specs import spec as base_spec
from tests.engine.test_isolation import available
from vataga import shipped
from vataga.engine import adapter_agent, journal, processes, settings
from vataga.engine.agent import AgentError
from tests.collector import as_given

FAKE = Path(__file__).parent / "fixtures" / "adapter_fake.py"
SECRET = "synthetic-live-value-1001"
ROOT = str(Path(adapter_agent.__file__).resolve().parents[2])


def load(tmp_path, extra=""):
    body = f'[agents]\nstop_grace = 5\n[agents.claude]\nprogram = ["{{python}}", {json.dumps(str(FAKE))}]\n' + extra
    return settings.load(None, tmp_path / "machine.toml", body, shipped=shipped.DIR)


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    (tmp_path / "work").mkdir()
    clock = Clock()
    agent = adapter_agent.AdapterAgent(load(tmp_path), "claude", tmp_path / "agents", clock=clock)
    agent.clock = clock
    return tmp_path, agent


def spec_for(tmp_path, word, **more):
    return base_spec(**{"folder": str(tmp_path / "work"), "prompt": word, "tools": (), "hooks": (), "mcp_servers": {}, "endpoint": None, **more})


def finished(agent, handle):
    deadline = time.time() + 30
    while agent.poll(handle) != "finished":
        assert time.time() < deadline, "the run did not finish"
        time.sleep(0.05)


def scrubbed(agent, handle, hidden):
    """The scrub waits until no process of the run is left (the adapter writes `exit` a moment before it ends)."""
    deadline = time.time() + 30
    while not agent.scrub(handle, hidden):
        assert time.time() < deadline, "the run's processes did not end"
        time.sleep(0.05)


def ready(tmp_path, agent, handle):
    deadline = time.time() + 30
    while not (agent.state / handle / "ready").exists():
        assert time.time() < deadline
        time.sleep(0.05)


def test_start_writes_run_json_no_secret(world):
    tmp_path, agent = world
    handle = agent.start(spec_for(tmp_path, "done"), env={"LIVE": SECRET})
    finished(agent, handle)
    home = agent.state / handle
    for name in ("run.json", "agent.json", "hidden.json"):
        assert SECRET not in (home / name).read_text()
    assert json.loads((home / "agent.json").read_text())["adapter"] == "claude"
    assert oct((home / "run.json").stat().st_mode & 0o777) == "0o600"
    seen = json.loads((home / "seen.json").read_text())
    assert seen["secret_names"] == ["LIVE"]                    # it came over stdin
    assert SECRET not in " ".join(json.loads((home / "agent.json").read_text()).get("argv", []))
    assert not any(SECRET in str(p.read_bytes()) for p in home.iterdir() if p.name in ("run.json", "agent.json", "err.txt", "hidden.json"))


def test_pythonpath_pinned(world, monkeypatch):
    tmp_path, agent = world
    monkeypatch.setenv("PYTHONPATH", "/somewhere/else")
    handle = agent.start(spec_for(tmp_path, "done"))
    finished(agent, handle)
    seen = json.loads((agent.state / handle / "seen.json").read_text())["env"]
    assert as_given(seen)["PYTHONPATH"] == ROOT == adapter_agent.pythonpath()
    assert seen["TMPDIR"] == str(adapter_agent.tmp_of(journal.state_root(), str(tmp_path / "work")))
    assert seen["AGENT_DIR"] == str(agent.state / handle) and seen["VATAGA_RUN"]


def test_finished_outcome_to_result(world):
    tmp_path, agent = world
    handle = agent.start(spec_for(tmp_path, "done now"))
    with pytest.raises(RuntimeError) if agent.poll(handle) == "running" else __import__("contextlib").nullcontext():
        agent.result(handle)
    finished(agent, handle)
    done = agent.result(handle)
    assert done == {"verdict": "done", "data": {"words": "done now"}, "session": "s1",
                    "usage": {"input": 1, "output": 2, "cache_read": 0, "cache_write": 0, "reasoning": 0},
                    "failure": None}      # the AgentResult carries the failure key, None when the verdict is not failed
    assert agent.result(handle) == done and (agent.state / handle / "result.json").exists()


def test_die_without_outcome_failed_with_tail(world):
    tmp_path, agent = world
    handle = agent.start(spec_for(tmp_path, "die"))
    finished(agent, handle)
    done = agent.result(handle)
    assert done["verdict"] == "failed" and done["data"]["reason"] == "adapter exited 3: boom: the fake adapter died"


def test_result_after_engine_restart(world):
    tmp_path, agent = world
    handle = agent.start(spec_for(tmp_path, "done"))
    finished(agent, handle)
    again = adapter_agent.AdapterAgent(load(tmp_path), "claude", tmp_path / "agents")
    assert again.poll(handle) == "finished" and again.result(handle)["data"] == {"words": "done"}
    assert again.poll("never") == "unknown"


def test_handle_in_use_refused(world):
    tmp_path, agent = world
    handle = agent.start(spec_for(tmp_path, "done"), handle="h1")
    with pytest.raises(FileExistsError):
        agent.start(spec_for(tmp_path, "done"), handle="h1")
    finished(agent, handle)


def test_stop_term_then_token_wide(world):
    tmp_path, agent = world
    handle = agent.start(spec_for(tmp_path, "ignore-term"))
    ready(tmp_path, agent, handle)
    home = agent.state / handle
    child = int((home / "child.pid").read_text())
    assert agent.stop(handle) == "signalled"
    deadline = time.time() + 10
    while not (home / "term").exists():
        assert time.time() < deadline, "the adapter did not receive SIGTERM"
        time.sleep(0.05)
    time.sleep(0.3)
    assert processes.process_start(child) is not None, "the leader's child got a signal before the grace passed"
    assert agent.stop(handle) == "signalled" and processes.process_start(child) is not None
    agent.clock.now += 6                                   # agents.stop_grace is 5
    assert agent.stop(handle) == "signalled"
    deadline = time.time() + 10
    while processes.process_start(child) is not None:
        assert time.time() < deadline, "the token-wide signal did not reach the child"
        time.sleep(0.05)
    assert agent.poll(handle) == "running"                 # the adapter itself ignores SIGTERM
    assert agent.stop(handle, force=True) == "signalled"
    finished(agent, handle)
    assert agent.stop(handle) == "gone"


def test_stop_asks_the_adapter_to_write_stopped(world):
    tmp_path, agent = world
    handle = agent.start(spec_for(tmp_path, "hang"))
    ready(tmp_path, agent, handle)
    assert agent.stop(handle) == "signalled"
    finished(agent, handle)
    assert agent.result(handle)["verdict"] == "stopped"


def test_lost_leader_kills_left_processes(world):
    tmp_path, agent = world
    handle = agent.start(spec_for(tmp_path, "ignore-term"))
    ready(tmp_path, agent, handle)
    home = agent.state / handle
    child = int((home / "child.pid").read_text())
    info = json.loads((home / "agent.json").read_text())
    os.kill(info["pid"], signal.SIGKILL)                   # the leader dies without `exit`
    deadline = time.time() + 10
    while processes.alive(info):
        assert time.time() < deadline
        time.sleep(0.05)
    assert agent.poll(handle) == "running" and processes.process_start(child) is not None or processes.process_start(child) is None
    deadline = time.time() + 15
    while agent.poll(handle) != "finished":
        assert time.time() < deadline, "the left process was not ended"
        agent.clock.now += 6                               # past the grace: SIGKILL
        time.sleep(0.1)
    done = agent.result(handle)
    assert done["verdict"] == "lost" and done["data"] == {"reason": "process gone", "exit": None}
    assert done["failure"] == {"kind": "lost", "scope": None, "retry_after": None, "stage": None, "detail": "process gone"}
    assert processes.process_start(child) is None


def test_hidden_masked_in_outcome_and_events(world):
    tmp_path, agent = world
    handle = agent.start(spec_for(tmp_path, "secret"), env={"LIVE": SECRET})
    finished(agent, handle)
    home = agent.state / handle
    assert SECRET not in (home / "outcome.json").read_text() and SECRET not in (home / "events.jsonl").read_text()
    done = agent.result(handle, hidden=[SECRET])
    assert SECRET not in json.dumps(done) and "***" in done["data"]["echo"]


def test_hidden_masked_when_the_result_is_read(world):
    tmp_path, agent = world
    handle = agent.start(spec_for(tmp_path, "done"))
    finished(agent, handle)
    done = agent.result(handle, hidden=["words"])      # `result` masks what it is told to, whatever the adapter did
    assert "words" not in json.dumps(done["data"])


def test_hide_masks_the_failure_detail():
    done = {"verdict": "failed", "data": {}, "session": None,
            "failure": {"kind": "client", "scope": None, "retry_after": None, "stage": None, "detail": f"bad key {SECRET}"}}
    hidden = adapter_agent.AdapterAgent.hide(done, [SECRET])
    assert SECRET not in json.dumps(hidden) and "***" in hidden["failure"]["detail"]
    assert hidden["failure"]["kind"] == "client"


def test_scrub_covers_new_files(world):
    tmp_path, agent = world
    handle = agent.start(spec_for(tmp_path, "done"), env={"LIVE": SECRET})
    finished(agent, handle)
    agent.result(handle)
    home = agent.state / handle
    for name in ("run.json", "events.jsonl", "outcome.json", "err.txt"):
        with (home / name).open("a") as out:
            out.write(f" {SECRET}\n" if name in ("events.jsonl", "err.txt") else "")
    for name in ("run.json", "outcome.json"):
        data = json.loads((home / name).read_text())
        data["planted"] = SECRET
        (home / name).write_text(json.dumps(data))
    assert agent.pending_scrubs() == [handle]
    scrubbed(agent, handle, [SECRET])
    for name in ("run.json", "events.jsonl", "outcome.json", "err.txt", "result.json"):
        assert SECRET not in (home / name).read_text()
    assert agent.pending_scrubs() == []
    assert agent.scrub(handle, [SECRET]) is True


def test_scrub_unverified_deletes(world):
    tmp_path, agent = world
    handle = agent.start(spec_for(tmp_path, "done"), env={"LIVE": SECRET})
    finished(agent, handle)
    home = agent.state / handle
    scrubbed(agent, handle, None)
    assert not (home / "outcome.json").exists() and not (home / "run.json").exists()


def test_tmpdir_outside_worktree(world):
    tmp_path, agent = world
    handle = agent.start(spec_for(tmp_path, "done", tmpdir="/ignored"))
    finished(agent, handle)
    tmp = adapter_agent.tmp_of(journal.state_root(), str(tmp_path / "work"))
    assert tmp.is_dir() and tmp.parent == journal.state_root() / "tmp" and len(tmp.name) == 16
    assert not (tmp_path / "work" / ".vataga").exists()
    from vataga.agents import protocol
    assert protocol.read_run(agent.state / handle).tmpdir == str(tmp)
    assert adapter_agent.tmp_of(tmp_path, str(tmp_path / "work")) != adapter_agent.tmp_of(tmp_path, str(tmp_path))


def test_tools_refused_without_mcp(world):
    tmp_path, agent = world
    with pytest.raises(AgentError, match="tools not supported"):
        agent.start(spec_for(tmp_path, "done", tools=("browser",)))
    assert not agent.state.exists() or list(agent.state.iterdir()) == []


def test_no_program_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    (tmp_path / "work").mkdir()
    loaded = settings.load(None, tmp_path / "machine.toml", "", shipped=shipped.DIR)
    with pytest.raises(AgentError, match="program"):
        adapter_agent.AdapterAgent(loaded, "nope", tmp_path / "agents").start(spec_for(tmp_path, "done"))      # a name with no `agents.<a>.program`


def test_secrets_too_large_refused(world):
    tmp_path, agent = world
    with pytest.raises(AgentError, match="too large"):
        agent.start(spec_for(tmp_path, "done"), env={"BIG": "x" * 70000})


ADAPTER = next((name for name in ("bwrap", "unshare") if available(name)), None)
needs_boundary = pytest.mark.skipif(ADAPTER is None, reason="no boundary works on this machine")
SYSTEM = ["/usr", "/bin", "/sbin", "/lib", "/lib64", "/etc"]


def inside(tmp_path):
    """The settings of an isolated launch: the system folders and the fake's folder are visible, nothing else of the machine is."""
    table = {"adapter": ADAPTER, "expose": [*SYSTEM, str(FAKE.parent)], "hide": []}
    body = "[isolation]\n" + "".join(f"{name} = {json.dumps(value)}\n" for name, value in table.items())
    return load(tmp_path, body)


@needs_boundary
def test_isolated_start_inside_boundary(world):
    tmp_path, _ = world
    (tmp_path / "outside").write_text("not exposed")
    agent = adapter_agent.AdapterAgent(inside(tmp_path), "claude", tmp_path / "agents")
    handle = agent.start(spec_for(tmp_path, "done", tool_env={"OUTSIDE": str(tmp_path / "outside")}), env={"LIVE": SECRET}, isolate=True)
    finished(agent, handle)
    done = agent.result(handle)
    assert done["verdict"] == "done", done
    seen = json.loads((agent.state / handle / "seen.json").read_text())
    assert seen["outside"] is False and seen["secret_names"] == ["LIVE"]
    assert as_given(seen["env"])["PYTHONPATH"] == ROOT       # pinned inside the boundary as well
    assert seen["env"]["TMPDIR"] == str(adapter_agent.tmp_of(journal.state_root(), str(tmp_path / "work")))


@needs_boundary
def test_boundary_selftest(world):
    """Step 1 of the card: inside the boundary the package, `jsonschema` import and the tmp folder is writable
    (`data/boundary_recorded.txt` is what this printed on the machine that recorded it)."""
    from vataga.engine import isolation, test_runs
    tmp_path, _ = world
    tmp = adapter_agent.tmp_of(journal.state_root(), str(tmp_path / "work"))
    tmp.mkdir(parents=True)
    argv = [sys.executable, "-P", "-m", "vataga.agents.protocol", "--selftest"]
    command, env = isolation.launch(inside(tmp_path), argv, {"PYTHONPATH": ROOT, "TMPDIR": str(tmp)}, [tmp_path / "work", tmp],
                                    daemon=test_runs.inherited(os.environ), readable=isolation.program_paths())
    done = subprocess.run(command, env=env, capture_output=True, text=True, cwd="/", timeout=60)
    assert done.returncode == 0, done.stderr
    found = json.loads(done.stdout)
    assert found["package"] == str(Path(ROOT, "vataga", "agents")) and found["tmp_writable"] and found["imports"]["jsonschema"]


@needs_boundary
def test_isolated_interpreter_with_external_symlink_chain(world, monkeypatch):
    tmp_path, _ = world
    from vataga.engine import isolation
    outside = tmp_path / "outside"
    outside.mkdir()
    real = outside / "real"
    real.mkdir()
    link = real / "python"
    link.symlink_to(os.path.realpath(sys.executable))     # the base interpreter: a venv's own would need that venv mounted too
    alias = outside / "alias"
    alias.symlink_to(real, target_is_directory=True)
    sibling = real / "private"
    sibling.write_text("hidden")
    venv = tmp_path / "venv"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(venv)], check=True)
    site = next((venv / "lib").glob("python*/site-packages"))
    source = next(Path(path) for path in sys.path if (Path(path) / "jsonschema").is_dir())
    shutil.copytree(source, site, dirs_exist_ok=True)
    interpreter = venv / "bin" / "python"
    interpreter.unlink()
    interpreter.symlink_to(alias / "python")
    monkeypatch.setattr(sys, "executable", str(interpreter))
    monkeypatch.setattr(sys, "prefix", str(venv))
    paths = isolation.program_paths()
    assert str(link) in paths
    hidden_file = venv / "hidden-secret"
    hidden_file.write_text("secret")
    loaded = inside(tmp_path)
    loaded.values["isolation.hide"] = ([str(hidden_file)], "test")
    tmp = adapter_agent.tmp_of(journal.state_root(), str(tmp_path / "work"))
    tmp.mkdir(parents=True, exist_ok=True)
    argv = [str(interpreter), "-P", "-m", "vataga.agents.protocol", "--selftest"]
    command, env = isolation.launch(loaded, argv, {"PYTHONPATH": ROOT, "TMPDIR": str(tmp)},
                                    [tmp_path / "work", tmp], readable=paths)
    done = subprocess.run(command, env=env, capture_output=True, text=True, cwd="/", timeout=60)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout)["imports"]["jsonschema"]
    command, env = isolation.launch(loaded, ["/bin/sh", "-c", 'test ! -e "$1" && ! echo x >> "$2" && test ! -s "$3"',
                                           "sh", str(sibling), str(link), str(hidden_file)], {}, [], readable=paths)
    done = subprocess.run(command, env=env, capture_output=True, text=True, cwd="/", timeout=60)
    assert done.returncode == 0, done.stderr
    agent = adapter_agent.AdapterAgent(loaded, "claude", tmp_path / "agents")
    handle = agent.start(spec_for(tmp_path, "done"), isolate=True)
    finished(agent, handle)
    assert agent.result(handle)["verdict"] == "done"
