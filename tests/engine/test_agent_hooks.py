"""The hooks a repository's agent runs get (vataga/engine/agent_hooks.py): the neutral words, the entries of the run spec and the data of the gate."""
import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

import vataga
from vataga import shipped
from vataga.agents import hooks as adapter_hooks, protocol
from vataga.engine import agent_hooks, agents, processes, settings
from vataga.engine.agents import RoutedAgent

REPO = "acme/app"
BASE = f'[repositories."{REPO}"]\npath = "/x"\n'
GATE = "command-gate git-add wait test-run"
ROOT = str(Path(vataga.__file__).resolve().parent.parent)


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    monkeypatch.setattr(processes, "STATE", tmp_path / "agents")
    for name in list(os.environ):
        if name.startswith(("TEST_AFFECTED_", "VATAGA_TEST_AFFECTED", "VATAGA_HOOK_DATA")):
            monkeypatch.delenv(name)
    return tmp_path / "home"


def load(tmp_path, text=""):
    return settings.load(None, tmp_path / "machine.toml", BASE + text, shipped=shipped.DIR)


def spec_of(loaded, folder="/w"):
    return agents.spec_of(loaded, REPO, "worker", "claude:sonnet", folder, "go", "medium")


def gate(entry, payload_command, home, cwd):
    """One hook entry run the way the adapter runs it (C5): its words after `vataga hook`, the payload on stdin, the run's folder in the environment."""
    env = {**os.environ, "PYTHONPATH": ROOT, "VATAGA_RUN_HOME": str(home)}
    payload = json.dumps({"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": payload_command}, "cwd": str(cwd)})
    return subprocess.run([sys.executable, "-P", "-m", "vataga", "hook", *entry.command.split()], input=payload, capture_output=True,
                          text=True, env=env, cwd=cwd)


def test_hook_words_neutral_shipped(tmp_path):
    entry = agent_hooks.entries(load(tmp_path), REPO)["command gate"]
    assert entry == protocol.HookEntry("command gate", "before_tool", "shell", GATE, 10)


def test_spec_carries_the_entries_and_the_gate_data(tmp_path):
    text = f'[repositories."{REPO}".tests.forbid.npm]\nprogram = "npm"\nforms = ["test"]\ninstead = "use the tool"\n'
    spec = spec_of(load(tmp_path, text))
    assert [(h.name, h.event, h.matcher) for h in spec.hooks] == [("command gate", "before_tool", "shell")]
    assert set(spec.gate_data) == {"test_runs"} and set(spec.gate_data["test_runs"]) == {"test-affected", "npm"}
    assert spec.gate_data["test_runs"]["npm"]["forms"] == ["test"]


def test_no_gate_data_without_hooks(tmp_path):
    loaded = load(tmp_path)
    spec = agents.spec_of(loaded, None, "worker", "claude:sonnet", "/w", "go", "medium")
    assert spec.hooks == () and spec.gate_data == {}


def test_the_gate_refuses_a_whole_run_from_run_json(tmp_path):
    spec = spec_of(load(tmp_path), str(tmp_path))
    run = tmp_path / "run"
    run.mkdir()
    protocol.write_run(run, spec)
    entry = spec.hooks[0]
    assert gate(entry, "tools/test-affected --all", run, tmp_path).returncode == 2
    assert gate(entry, "tools/test-affected --range a...b", run, tmp_path).returncode == 0


def test_hook_ignores_a_vataga_package_in_the_worktree(tmp_path):
    """The adapter starts `vataga hook` with `-P` and the engine's own package root, never a `vataga` of the folder it runs in."""
    fake = tmp_path / "fake"
    (fake / "vataga").mkdir(parents=True)
    (fake / "vataga" / "__init__.py").write_text("raise SystemExit(7)\n")
    spec = spec_of(load(tmp_path), str(fake))
    run = tmp_path / "run"
    run.mkdir()
    protocol.write_run(run, spec)
    assert adapter_hooks.run_hooks(run, spec, {}, "before_tool", "shell", {"command": "ls"}, "s").allow


def test_tool_entry_follows_the_set_tool(tmp_path):
    tool = tmp_path / "run-tests"
    tool.write_text("#!/bin/sh\n")
    tool.chmod(tool.stat().st_mode | stat.S_IXUSR)
    spec = spec_of(load(tmp_path, f'[tests]\ntool = "{tool}"\n'), str(tmp_path))
    assert spec.gate_data["test_runs"]["test-affected"]["program"] == "run-tests"
    run = tmp_path / "run"
    run.mkdir()
    protocol.write_run(run, spec)
    assert gate(spec.hooks[0], "run-tests --all", run, tmp_path).returncode == 2


def test_forbid_entry_with_bare_and_string_forms_loads(tmp_path):
    spec = spec_of(load(tmp_path, f'[repositories."{REPO}".tests.forbid.vitest]\nprogram = "vitest"\nbare = true\nforms = ["run"]\n'))
    entry = spec.gate_data["test_runs"]["vitest"]
    assert entry["bare"] is True and entry["forms"] == ["run"]


def test_journal_hooks_field(tmp_path):
    loaded = load(tmp_path, '[providers.hermes]\nagent = "hermes"\n')
    routed = RoutedAgent(loaded, state=tmp_path / "agents", repository=REPO)
    assert routed.hooks_of("claude:sonnet") == ["command gate"]
    assert routed.hooks_of("codex:terra") == ["command gate"]
    assert routed.hooks_of("hermes:m") == "none: the hermes command path takes no hooks"
    assert RoutedAgent(loaded, state=tmp_path / "agents").hooks_of("claude:sonnet") == "none: the repository has no hooks"
    named = load(tmp_path, f'[repositories."{REPO}".hooks.audit]\nevent = "after_tool"\nmatcher = ""\ncommand = "output-gate claude"\ntimeout = 5\n')
    assert RoutedAgent(named, repository=REPO).hooks_of("claude:sonnet") == ["audit", "command gate"]


@pytest.mark.parametrize("text, key", [
    ('[repository_defaults.hooks."command gate"]\ncommand = "no-such-hook"\n', "repository_defaults.hooks.command gate.command"),
    ('[repository_defaults.hooks."command gate"]\ncommand = "command-gate test-runs"\n', "repository_defaults.hooks.command gate.command"),
    ('[repository_defaults.tests.forbid.npm]\nprogram = ""\n', "repository_defaults.tests.forbid.npm"),
])
def test_bad_entries_are_settings_errors(tmp_path, text, key):
    with pytest.raises(settings.SettingsError) as error:
        load(tmp_path, text)
    assert key in str(error.value) or key in (error.value.path or "")


@pytest.mark.parametrize("old, new", [("PreToolUse", "before_tool"), ("PostToolUse", "after_tool"), ("UserPromptSubmit", "prompt")])
def test_old_hook_event_refused(tmp_path, old, new):
    with pytest.raises(settings.SettingsError) as error:
        load(tmp_path, f'[repository_defaults.hooks."command gate"]\nevent = "{old}"\n')
    assert error.value.path == "repository_defaults.hooks.command gate.event" and new in str(error.value) and old in str(error.value)


def test_unknown_hook_event_refused(tmp_path):
    with pytest.raises(settings.SettingsError, match="before_tool, after_tool, prompt"):
        load(tmp_path, '[repository_defaults.hooks."command gate"]\nevent = "on_save"\n')


@pytest.mark.parametrize("old, new", [("Bash", "shell"), ("Read", "read"), ("Edit", "edit")])
def test_old_matcher_refused(tmp_path, old, new):
    with pytest.raises(settings.SettingsError) as error:
        load(tmp_path, f'[repository_defaults.hooks."command gate"]\nmatcher = "{old}"\n')
    assert error.value.path == "repository_defaults.hooks.command gate.matcher" and new in str(error.value)


def test_neutral_matchers_and_the_empty_one_load(tmp_path):
    for matcher in ("shell", "read", "edit", ""):
        load(tmp_path, f'[repository_defaults.hooks."command gate"]\nmatcher = "{matcher}"\n')


def test_hooks_args_refused(tmp_path):
    with pytest.raises(settings.SettingsError) as error:
        load(tmp_path, '[agents.claude]\nhooks_args = ["--settings", "{hooks_file}"]\n')
    assert "agents.claude.hooks_args" in str(error.value) and "program" in str(error.value)


def test_client_table_is_a_setting(tmp_path):
    loaded = load(tmp_path)
    assert loaded.table("agents.claude.client") == {"binary": "claude", "write_mode": "bypassPermissions", "read_mode": "acceptEdits"}
    assert loaded.value("agents.claude.program") == ["{python}", "-P", "-m", "vataga.agents.claude"]
    assert loaded.value("agents.claude.command") is None and loaded.value("agents.claude.write_args") is None
