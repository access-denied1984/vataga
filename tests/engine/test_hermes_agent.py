"""The Hermes adapter of the agent port: `AdapterAgent` over `python -m vataga.agents.hermes`, against the fake gateway that replays
messages recorded from the real one (tests/agents/data/hermes_<case>.jsonl, tests/engine/hermes_client.py)."""
import json
import os
import shutil
import signal
import tempfile
import time
from pathlib import Path

import pytest

from vataga import shipped
from vataga.engine import agents, processes, settings
from tests.engine import hermes_client

pytestmark = hermes_client.needs_gateway          # websockets is a declared dependency; an environment without it skips these


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    short = Path(tempfile.mkdtemp(prefix="g", dir="/tmp"))        # a run's unix socket lives in its state folder
    monkeypatch.setattr(processes, "STATE", short)
    folder = tmp_path / "folder"
    folder.mkdir()
    yield tmp_path, folder, monkeypatch
    hermes_client.stop()
    shutil.rmtree(short, ignore_errors=True)


ASKED = {"question": "Which?", "options": [{"id": "a", "label": "A"}]}

def connect(tmp_path, monkeypatch, result=None, case="final"):
    (tmp_path / "engine.toml").write_text('[agent]\nadapter = "hermes"\n' + hermes_client.install(tmp_path, monkeypatch, result, case))
    loaded = settings.load(None, machine_file=tmp_path / "machine.toml", shipped=shipped.DIR)
    return loaded, agents.connect(loaded)


def start(loaded, agent, folder, **more):
    return agent.start(agents.spec_of(loaded, None, "worker", "claude:sonnet", str(folder), "go", "high"), **more)


def wait_finished(agent, handle):
    for _ in range(200):
        if agent.poll(handle) == "finished":
            return
        time.sleep(0.05)
    raise AssertionError("agent did not finish")


def test_verdict_session_and_usage_are_read(env):
    tmp_path, folder, monkeypatch = env
    loaded, agent = connect(tmp_path, monkeypatch, {"verdict": "ask_owner", "data": ASKED})
    handle = start(loaded, agent, folder)
    wait_finished(agent, handle)
    result = agent.result(handle)
    assert (result["verdict"], result["data"], result["session"]) == ("ask_owner", ASKED, hermes_client.SESSION)
    assert result["usage"] and set(result["usage"]) == {"input", "output", "cache_read", "cache_write", "reasoning"}
    [created] = hermes_client.sent("session.create")
    assert (created["profile"], created["model"], created["reasoning"]) == ("claude", "sonnet", "high")


def test_the_prompt_is_one_text_with_the_final_instruction(env):
    tmp_path, folder, monkeypatch = env
    loaded, agent = connect(tmp_path, monkeypatch)
    handle = agent.start(agents.spec_of(loaded, None, "worker", "claude:sonnet", str(folder), 'a "b" $(c) d', "high"))
    wait_finished(agent, handle)
    assert hermes_client.sent("prompt.submit")[0]["text"] == 'a "b" $(c) d'


def test_result_retry_then_failed(env):
    tmp_path, folder, monkeypatch = env
    loaded, agent = connect(tmp_path, monkeypatch, case="retry_failed")
    handle = start(loaded, agent, folder)
    wait_finished(agent, handle)
    result = agent.result(handle)
    assert result["verdict"] == "failed" and result["data"]["errors"]
    assert len(hermes_client.sent("prompt.submit")) == 2


def test_adapter_killed_is_lost(env):
    tmp_path, folder, monkeypatch = env
    loaded, agent = connect(tmp_path, monkeypatch, case="interrupt")      # the turn never ends by itself
    handle = start(loaded, agent, folder)
    for _ in range(200):
        if hermes_client.sent("prompt.submit"):
            break
        time.sleep(0.05)
    pid = json.loads((processes.STATE / handle / "agent.json").read_text())["pid"]
    os.killpg(os.getpgid(pid), signal.SIGKILL)
    wait_finished(agent, handle)
    assert agent.result(handle)["verdict"] == "lost"


def test_stop_during_a_turn_is_stopped(env):
    tmp_path, folder, monkeypatch = env
    loaded, agent = connect(tmp_path, monkeypatch, case="interrupt")
    handle = start(loaded, agent, folder)
    for _ in range(200):
        if hermes_client.sent("prompt.submit"):
            break
        time.sleep(0.05)
    agent.stop(handle)
    wait_finished(agent, handle)
    assert agent.result(handle)["verdict"] == "stopped"
    assert hermes_client.sent("session.interrupt")


def test_engine_restart_reads_the_result_once(env):
    tmp_path, folder, monkeypatch = env
    loaded, agent = connect(tmp_path, monkeypatch, {"verdict": "ask_owner", "data": ASKED})
    handle = start(loaded, agent, folder)
    restarted = agents.connect(loaded)                 # a new engine: no memory of the process
    wait_finished(restarted, handle)
    first = restarted.result(handle)
    assert first["verdict"] == "ask_owner" and first["data"] == ASKED and first["session"] == hermes_client.SESSION
    assert agents.connect(loaded).result(handle) == first
    assert len(hermes_client.sent("session.create")) == 1         # the agent ran once


def test_the_engine_names_the_handle_and_the_adapter_keeps_state_under_it(env):
    tmp_path, folder, monkeypatch = env
    loaded, agent = connect(tmp_path, monkeypatch)
    assert start(loaded, agent, folder, handle="chosen") == "chosen"
    assert (processes.STATE / "chosen" / "agent.json").exists()
    wait_finished(agent, "chosen")
    with pytest.raises(FileExistsError):
        start(loaded, agent, folder, handle="chosen")


def test_a_handle_the_adapter_never_saw_is_unknown(env):
    tmp_path, folder, monkeypatch = env
    loaded, agent = connect(tmp_path, monkeypatch)
    assert agent.poll("never-started") == "unknown"
