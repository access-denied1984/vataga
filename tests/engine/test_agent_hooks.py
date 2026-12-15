"""The hooks a repository's agent runs get (vataga/engine/agent_hooks.py): settings, the file the client reads, the data of the gate."""
import json
import os
import shlex
import stat
import subprocess
import time
from pathlib import Path

import pytest

import vataga
from vataga import shipped
from vataga.engine import agent_hooks, processes, settings
from vataga.engine import run as run_module
from vataga.engine.agents import RoutedAgent

REPO = "acme/app"
BASE = f'[repositories."{REPO}"]\npath = "/x"\n'
SH = '[agents.claude]\ncommand = "sh -c {prompt} sh {hooks_args}"\n'
GATE = "command-gate git-add wait test-run"


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    monkeypatch.setattr(processes, "STATE", tmp_path / "agents")
    for name in list(os.environ):
        if name.startswith(("TEST_AFFECTED_", "VATAGA_TEST_AFFECTED", "VATAGA_HOOK_DATA")):
            monkeypatch.delenv(name)
    return tmp_path / "home"


def load(tmp_path, text=SH):
    return settings.load(None, tmp_path / "machine.toml", BASE + text, shipped=shipped.DIR)


def wait(agent, handle):
    deadline = time.time() + 60
    while agent.poll(handle) != "finished":
        assert time.time() < deadline
        time.sleep(0.05)


def agent_run(tmp_path, loaded):
    work = tmp_path / "work"
    work.mkdir(exist_ok=True)
    agent = processes.from_settings(loaded, "claude", lambda lines: None, state=tmp_path / "agents", repository=REPO)
    handle = agent.start("worker", "p:m", str(work), f'cp "$2" {work}/hooks.txt; env > {work}/env.txt')
    wait(agent, handle)
    return tmp_path / "agents" / handle, work


def written(tmp_path, text=SH):
    home, work = agent_run(tmp_path, load(tmp_path, text))
    return home, json.loads((work / "hooks.txt").read_text()), work


def hook_command(settings_file):
    return settings_file["hooks"]["PreToolUse"][0]["hooks"][0]["command"]


def gate(command, payload_command, data=None, cwd=None):
    env = {**os.environ}
    env.pop("VATAGA_HOOK_DATA", None)
    if data:
        env["VATAGA_HOOK_DATA"] = str(data)
    payload = json.dumps({"tool_input": {"command": payload_command}, "cwd": str(cwd or os.getcwd())})
    return subprocess.run(command, shell=True, input=payload, capture_output=True, text=True, env=env, cwd=cwd)


def test_shipped_claude_run_gets_the_gate_settings(tmp_path):
    _, found, _ = written(tmp_path)
    entry = found["hooks"]["PreToolUse"][0]
    assert entry["matcher"] == "Bash"
    assert entry["hooks"][0]["command"].endswith("hook command-gate git-add wait test-run")
    assert entry["hooks"][0]["timeout"] == 10 and entry["hooks"][0]["type"] == "command"


def test_hook_command_runs_the_engines_own_code(tmp_path):
    _, found, _ = written(tmp_path)
    assert hook_command(found).startswith(shlex.join(agent_hooks.hook_argv()[:-1]))
    assert "-P" in agent_hooks.hook_argv()
    assert agent_hooks.hook_argv()[1] == "PYTHONPATH=" + str(Path(vataga.__file__).resolve().parent.parent)


def test_hook_ignores_a_vataga_package_in_the_worktree(tmp_path):
    _, found, _ = written(tmp_path)
    fake = tmp_path / "fake"
    (fake / "vataga").mkdir(parents=True)
    (fake / "vataga" / "__init__.py").write_text("raise SystemExit(7)\n")
    assert gate(hook_command(found), "ls", cwd=fake).returncode == 0


def test_hook_data_names_the_forbidden_runs(tmp_path):
    text = SH + f'[repositories."{REPO}".tests.forbid.npm]\nprogram = "npm"\nforms = ["test"]\ninstead = "use the tool"\n'
    home, _, work = written(tmp_path, text)
    env = dict(line.split("=", 1) for line in (work / "env.txt").read_text().splitlines() if "=" in line)
    assert env["VATAGA_HOOK_DATA"] == str(home / "hook-data.json")
    data = json.loads((home / "hook-data.json").read_text())
    assert set(data) == {"test_runs"} and set(data["test_runs"]) == {"test-affected", "npm"}
    assert data["test_runs"]["npm"]["forms"] == ["test"]


def test_the_written_gate_refuses_a_whole_run(tmp_path):
    home, found, work = written(tmp_path)
    result = gate(hook_command(found), "tools/test-affected --all", data=home / "hook-data.json", cwd=work)
    assert result.returncode == 2


def test_run_without_hooks_gets_no_words(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    agent = processes.ProcessAgent("sh -c {prompt} sh {hooks_args}", lambda lines: None, state=tmp_path / "agents", hooks=None,
                                   hooks_args=["--settings", "{hooks_file}"])
    handle = agent.start("worker", "p:m", str(work), f'echo "$#" > {work}/argc.txt; env > {work}/env.txt')
    wait(agent, handle)
    assert (work / "argc.txt").read_text().strip() == "0"
    assert not (tmp_path / "agents" / handle / "hooks.json").exists()
    assert "VATAGA_HOOK_DATA" not in (work / "env.txt").read_text()
    assert agent.hooks_of() == "none: the repository has no hooks"


def test_adapter_without_hooks_args_is_journalled(tmp_path):
    from tests.engine import test_run as harness
    loaded = load(tmp_path, SH + "hooks_args = []\n")
    loaded_claude = load(tmp_path)

    def started(wanted):
        world, agent, engine = harness.build(tmp_path / ("a" if wanted is loaded else "b"), harness.SCRIPT)
        routed = RoutedAgent(wanted, state=tmp_path / "agents", repository=REPO)
        agent.hooks_of = routed.hooks_of
        harness.drive(engine, 5)
        return [e for e in harness.journal(tmp_path / ("a" if wanted is loaded else "b")).read()
                if e.get("started") == "worker" and e.get("runs") == "agent"][0]

    for name in ("a", "b"):
        (tmp_path / name).mkdir()
    assert started(loaded)["hooks"] == "none: agents.claude.hooks_args is empty"
    assert started(loaded_claude)["hooks"] == ["command gate"]


@pytest.mark.parametrize("text, key", [
    ('[repository_defaults.hooks."command gate"]\ncommand = "no-such-hook"\n', "repository_defaults.hooks.command gate.command"),
    ('[repository_defaults.hooks."command gate"]\ncommand = "command-gate test-runs"\n', "repository_defaults.hooks.command gate.command"),
    ('[repository_defaults.tests.forbid.npm]\nprogram = ""\n', "repository_defaults.tests.forbid.npm"),
])
def test_bad_entries_are_settings_errors(tmp_path, text, key):
    with pytest.raises(settings.SettingsError) as error:
        load(tmp_path, SH + text)
    assert key in str(error.value) or key in (error.value.path or "")


def test_tool_entry_follows_the_set_tool(tmp_path):
    tool = tmp_path / "run-tests"
    tool.write_text("#!/bin/sh\n")
    tool.chmod(tool.stat().st_mode | stat.S_IXUSR)
    home, found, work = written(tmp_path, SH + f'[tests]\ntool = "{tool}"\n')
    data = json.loads((home / "hook-data.json").read_text())
    assert data["test_runs"]["test-affected"]["program"] == "run-tests"
    assert gate(hook_command(found), "run-tests --all", data=home / "hook-data.json", cwd=work).returncode == 2
    (tmp_path / "other").mkdir()
    home, _, _ = written(tmp_path / "other")
    assert json.loads((home / "hook-data.json").read_text())["test_runs"]["test-affected"]["program"] == "test-affected"


def test_forbid_entry_with_bare_and_string_forms_loads(tmp_path):
    home, _, _ = written(tmp_path, SH + f'[repositories."{REPO}".tests.forbid.vitest]\nprogram = "vitest"\nbare = true\nforms = ["run"]\n')
    entry = json.loads((home / "hook-data.json").read_text())["test_runs"]["vitest"]
    assert entry["bare"] is True and entry["forms"] == ["run"]
