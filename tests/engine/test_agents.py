"""The agent adapters chosen by settings: every client runs through its adapter program.

Claude runs over `tests/agents/fake_claude.py`, Codex over `fake_app_server.py` and Hermes over `fake_gateway.py`, each replaying messages
recorded from the real client (tests/agents/data)."""
from vataga import shipped
import os
import shutil
import tempfile
import time
from pathlib import Path

import pytest

from vataga.engine import adapter_agent, agents, processes, run, settings
from vataga.engine.journal import state_root
from vataga.engine.adapters.legacy_readers import readers_of
from tests.engine import claude_client, codex_client, hermes_client

FIXTURES = Path(__file__).parent / "fixtures"
CLAUDE_SESSION = claude_client.SESSION                     # the session of the recorded adapter run
OLD_CLAUDE_SESSION = "4a0839da-7fc3-4761-99f1-5403e0a68758"      # the session of the recorded command-path output (fixtures/claude_stream.jsonl)
CODEX_SESSION = codex_client.SESSION                       # the thread of the recorded app-server run
OLD_CODEX_SESSION = "01a2463b-e4ac-72d3-bb81-41ad2c54815f"      # the thread of the recorded command-path output (fixtures/codex_stream.jsonl)
OLD_HERMES_SESSION = "local-9ec31811bbfe6f737a0a00fc43e36993ffa817b2195aa9797ef0ad4a0751ac62"      # the session of the recorded command-path output (fixtures/hermes_stream.jsonl)
HERMES_SESSION = hermes_client.SESSION                     # the session of the recorded gateway run


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    short = Path(tempfile.mkdtemp(prefix="a", dir="/tmp"))        # a run's unix socket (`adapter.sock`) lives in its state folder: its path is limited to about 100 bytes
    monkeypatch.setattr(processes, "STATE", short)
    (tmp_path / "client.toml").write_text(claude_client.install(tmp_path, monkeypatch, {"verdict": "done", "data": {"n": 1}})
                                          + hermes_client.install(tmp_path, monkeypatch, {"verdict": "done", "data": {"n": 1}})
                                          + codex_client.install(tmp_path, monkeypatch, {"verdict": "done", "data": {"n": 1}}))      # last: a test appends keys to its table
    folder = tmp_path / "folder"
    folder.mkdir()
    yield tmp_path, folder
    hermes_client.stop()
    shutil.rmtree(short, ignore_errors=True)


def load(tmp_path, machine=""):
    client = tmp_path / "client.toml"
    (tmp_path / "engine.toml").write_text(machine + "\n" + (client.read_text() if client.exists() else ""))
    return settings.load(None, machine_file=tmp_path / "machine.toml", shipped=shipped.DIR)


def spec(loaded, role, model, folder, prompt, effort="medium", tools=()):
    return agents.spec_of(loaded, None, role, model, str(folder), prompt, effort, tools)


def run_agent(tmp_path, folder, machine, role, model, effort="high"):
    loaded = load(tmp_path, machine)
    adapter = agents.connect(loaded)
    handle = adapter.start(spec(loaded, role, model, folder, "go", effort))
    for _ in range(200):
        if adapter.poll(handle) == "finished":
            break
        time.sleep(0.05)
    else:
        raise AssertionError("agent did not finish")
    return adapter.result(handle), argv_of(tmp_path)


def argv_of(tmp_path):
    """The words the stand-in client was started with: the fake `codex`, `hermes` or else `claude`."""
    if (tmp_path / "codex.log").exists():
        return codex_client.log(tmp_path)[0]["argv"]
    if (tmp_path / "hermes.log").exists():
        return hermes_client.log(tmp_path)[0]["argv"]
    return claude_client.log(tmp_path)[0]["argv"]


def test_claude_gets_the_shipped_adapter_for_a_worker_and_its_session_is_read(env):
    tmp_path, folder = env
    result, argv = run_agent(tmp_path, folder, '[agent]\nadapter = "claude"\n', "worker", "claude:sonnet")
    assert result == {"verdict": "done", "data": {"n": 1}, "session": CLAUDE_SESSION,
                      "usage": {"input": 11, "output": 7, "cache_read": 3, "cache_write": 2, "reasoning": 0}}
    assert argv[:9] == ["-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose", "--model", "sonnet", "--effort"]
    assert argv[9:13] == ["high", "--permission-mode", "bypassPermissions", "--permission-prompt-tool"]
    assert "--name" in argv and argv[argv.index("--name") + 1] == "worker"
    seen = claude_client.log(tmp_path)[0]
    assert seen["cwd"] == str(folder.resolve()) and seen["config_dir"] == str(Path("~/.claude").expanduser())


def test_claude_role_runs_through_adapter(env):
    tmp_path, folder = env
    loaded = load(tmp_path, "")
    agent = agents.connect(loaded)
    handle = agent.start(spec(loaded, "worker", "claude:sonnet", folder, "go"))
    info = json.loads((processes.STATE / handle / "agent.json").read_text())
    assert info["adapter"] == "claude" and (processes.STATE / handle / "run.json").exists()
    until(lambda: agent.poll(handle) == "finished")
    assert agent.result(handle)["session"] == CLAUDE_SESSION


def test_no_result_file_in_worktree_for_claude(env):
    tmp_path, folder = env
    run_agent(tmp_path, folder, "", "worker", "claude:sonnet")
    assert list(folder.iterdir()) == []           # no `.vataga/`, no result file, no temporary folder: the model's result is its last message


@hermes_client.needs_gateway
def test_hermes_role_runs_through_adapter(env):
    tmp_path, folder = env
    loaded = load(tmp_path, '[providers.hermes]\nagent = "hermes"\n[agents.hermes.profiles]\nhermes = "alt"\n')
    agent = agents.connect(loaded)
    handle = agent.start(spec(loaded, "worker", "hermes:x", folder, "go", "high"))
    info = json.loads((processes.STATE / handle / "agent.json").read_text())
    assert info["adapter"] == "hermes" and (processes.STATE / handle / "run.json").exists()
    until(lambda: agent.poll(handle) == "finished")
    assert agent.of(handle).__class__.__name__ == "AdapterAgent"
    result = agent.result(handle)
    assert result["verdict"] == "done" and result["data"] == {"n": 1} and result["session"] == HERMES_SESSION
    assert list(folder.iterdir()) == []            # no result file, no `.vataga/`
    [created] = hermes_client.sent("session.create")
    assert created["cwd"] == str(folder.resolve()) and created["profile"] == "alt" and created["model"] == "x" and created["reasoning"] == "high"


def test_hermes_command_path_is_gone(tmp_path):
    loaded = load(tmp_path, "")
    assert loaded.value("agents.hermes.program") == ["{python}", "-P", "-m", "vataga.agents.hermes"]
    assert loaded.value("agents.hermes.command", None) is None
    assert loaded.table("agents.hermes.client") == {"binary": "hermes", "approval_answer": "deny"}
    assert loaded.value("agents.hermes.chat") and loaded.value("agents.hermes.chat_send", None) is None and loaded.table("agents.hermes.profiles")


def test_approval_answer_is_deny_or_allow(tmp_path):
    assert load(tmp_path, '[agents.hermes.client]\napproval_answer = "allow"\n').value("agents.hermes.client.approval_answer") == "allow"
    with pytest.raises(settings.SettingsError, match="approval_answer.*deny, allow"):
        load(tmp_path, '[agents.hermes.client]\napproval_answer = "maybe"\n')


def test_hermes_hooks_are_named_like_the_others(tmp_path):
    loaded = load(tmp_path, "")
    assert agents.RoutedAgent(loaded, repository=None).hooks_of("hermes:m") == "none: the repository has no hooks"


def test_codex_role_runs_through_adapter(env):
    tmp_path, folder = env
    loaded = load(tmp_path, "")
    agent = agents.connect(loaded)
    handle = agent.start(spec(loaded, "worker", "codex:terra", folder, "go"))
    info = json.loads((processes.STATE / handle / "agent.json").read_text())
    assert info["adapter"] == "codex" and (processes.STATE / handle / "run.json").exists()
    until(lambda: agent.poll(handle) == "finished")
    assert agent.of(handle).__class__.__name__ == "AdapterAgent"
    result = agent.result(handle)
    assert result["verdict"] == "done" and result["data"] == {"n": 1} and result["session"] == CODEX_SESSION
    assert result["usage"] == {"input": 8, "output": 5, "cache_read": 2, "cache_write": 0, "reasoning": 1}
    assert list(folder.iterdir()) == []            # no result file, no `.vataga/`
    started = next(m for m in codex_client.log(tmp_path)[1:] if m.get("method") == "thread/start")["params"]
    assert started["cwd"] == str(folder.resolve()) and started["sandbox"] == "danger-full-access" and started["approvalPolicy"] == "untrusted"


def test_codex_command_path_is_gone(tmp_path):
    loaded = load(tmp_path, "")
    assert loaded.value("agents.codex.program") == ["{python}", "-P", "-m", "vataga.agents.codex"]
    for key in ("command", "write_args", "read_args"):
        assert loaded.value(f"agents.codex.{key}", None) is None
    assert loaded.table("agents.codex.client") == {"binary": "codex", "write_mode": "danger-full-access", "read_mode": "workspace-write",
                                                   "approval_policy": "untrusted"}
    assert loaded.value("agents.codex.chat") and loaded.value("agents.codex.chat_send", None) is None


def test_codex_gate_shipped_on(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from vataga.engine import describe
    loaded = load(tmp_path, '[repositories."acme/app"]\npath = "/x"\n')
    made = agents.spec_of(loaded, "acme/app", "worker", "codex:terra", str(tmp_path), "go", "high")
    [hook] = made.hooks
    assert (hook.name, hook.event, hook.matcher) == ("command gate", "before_tool", "shell") and "command-gate" in hook.command
    assert made.gate_data["test_runs"]
    assert agents.RoutedAgent(loaded, state=tmp_path / "state", repository="acme/app").hooks_of("codex:terra") == ["command gate"]
    answer = {"protocol": 1, "capabilities": {"isolates": True, "endpoint": True, "mcp": False, "usage": True, "limits": True,
                                              "events": ["before_tool", "prompt"]}, "skills": [], "plugin": None, "hook_timeout": None, "version": "1"}
    monkeypatch.setattr(describe, "of", lambda *args: answer)
    ctx = SimpleNamespace(loaded=loaded, engine=SimpleNamespace(repository="acme/app", now=lambda: datetime.now(timezone.utc)), role="worker")
    assert run.capability_lacks(ctx, "worker")("codex:terra") is None


def test_model_mapping_kept(env):
    tmp_path, folder = env

    def sent_model():
        return next(m for m in codex_client.log(tmp_path)[1:] if m.get("method") == "thread/start")["params"]["model"]

    run_agent(tmp_path, folder, "", "worker", "codex:terra")
    assert sent_model() == "gpt-6.1-terra"                  # `terra` -> agents.codex.models
    (tmp_path / "codex.log").unlink()
    run_agent(tmp_path, folder, "", "worker", "codex:other")
    assert sent_model() == "other"                         # an unmapped model keeps its name, without the provider
    (tmp_path / "codex.log").unlink()
    run_agent(tmp_path, folder, '[agents.codex.models]\nterra = "x-1"\n', "worker", "codex:terra")
    assert sent_model() == "x-1"                           # the table is a setting


def test_codex_run_started_before_switch_read_by_process_agent(env):
    """A codex home of the command path (no `adapter` mark, `out.jsonl`, a result file in the folder) is read by the reader that started it."""
    tmp_path, folder = env
    loaded = load(tmp_path, "")
    home = processes.STATE / "old"
    home.mkdir(parents=True)
    (folder / ".vataga").mkdir()
    (folder / ".vataga" / "result.json").write_text('{"verdict": "done", "data": {"n": 2}}')
    (home / "agent.json").write_text(json.dumps({"pid": None, "started": None, "folder": str(folder), "role": "worker", "model": "codex:terra"}))
    (home / "out.jsonl").write_text((FIXTURES / "codex_stream.jsonl").read_text())
    (home / "exit").write_text("0")
    agent = agents.connect(loaded)
    assert type(agent.of("old")) is processes.ProcessAgent and agent.poll("old") == "finished"
    assert agent.result("old")["data"] == {"n": 2} and agent.result("old")["session"] == OLD_CODEX_SESSION


def test_finish_text_by_adapter(tmp_path):
    loaded = load(tmp_path, "")
    text = agents.finish_text(loaded, "claude:sonnet", ("done", "split"))
    assert text == ('When you have finished, end with your result as one JSON object '
                    '{"verdict": "<one of: done, split>", "data": {...}} and nothing after it.')
    assert agents.finish_text(loaded, "codex:terra", ("done", "split")) == text
    assert agents.finish_text(load(tmp_path, '[providers.hermes]\nagent = "hermes"\n'), "hermes:m", ("done", "split")) == text
    assert agents.finish_text(loaded, None, ("done",)) == agents.finish_text(loaded, "claude:x", ("done",))


def test_run_started_before_switch_read_by_process_agent(env):
    """A home of the command path (no `adapter` mark, `out.jsonl`, a result file in the folder) is read by the reader that started it."""
    tmp_path, folder = env
    loaded = load(tmp_path, "")
    home = processes.STATE / "old"
    home.mkdir(parents=True)
    (folder / ".vataga").mkdir()
    (folder / ".vataga" / "result.json").write_text('{"verdict": "done", "data": {"n": 2}}')
    (home / "agent.json").write_text(json.dumps({"pid": None, "started": None, "folder": str(folder), "role": "worker", "model": "claude:sonnet"}))
    (home / "out.jsonl").write_text((FIXTURES / "claude_stream.jsonl").read_text())
    (home / "exit").write_text("0")
    agent = agents.connect(loaded)
    assert agent.poll("old") == "finished"
    assert agent.result("old")["data"] == {"n": 2} and agent.result("old")["session"] == OLD_CLAUDE_SESSION


def test_a_prompt_that_starts_with_dashes_is_sent_whole(env):
    tmp_path, folder = env
    run_agent(tmp_path, folder, "", "worker", "codex:terra")
    prompt = "---\nname: worker\n---\nbody"
    loaded = load(tmp_path, "")
    adapter = agents.connect(loaded)
    handle = adapter.start(spec(loaded, "worker", "codex:terra", folder, prompt))
    until(lambda: adapter.poll(handle) == "finished")
    turn = [m for m in codex_client.log(tmp_path) if m.get("method") == "turn/start"][-1]
    assert turn["params"]["input"] == [{"type": "text", "text": prompt}]


def test_claude_is_the_shipped_adapter(env):
    tmp_path, folder = env
    result, argv = run_agent(tmp_path, folder, "", "worker", "claude:sonnet")
    assert argv[0] == "-p" and result["session"] == CLAUDE_SESSION


def test_a_provider_without_config_dir_sets_no_claude_config_dir(env, monkeypatch):
    tmp_path, folder = env
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "")
    run_agent(tmp_path, folder, '[providers.codex]\nagent = "claude"\n', "worker", "codex:terra")
    assert claude_client.log(tmp_path)[0]["config_dir"] == ""


def test_profile_word_from_profiles(env):
    tmp_path, folder = env
    loaded = load(tmp_path, '[agents.hermes.profiles]\nclaude = "alt"\n')
    assert agents.client_of(loaded, "claude:sonnet")["profile"] == "alt"
    assert agents.client_of(loaded, "other:m")["profile"] == "other"          # the provider's name by default


def test_hook_wait_reaches_the_run_spec_client(env):
    tmp_path, folder = env
    assert agents.client_of(load(tmp_path, "[agents]\nhook_wait = 7\n"), "claude:sonnet")["hook_wait"] == "7"
    assert agents.client_of(load(tmp_path, ""), "claude:sonnet")["hook_wait"] == "20"


def test_an_unknown_adapter_is_a_settings_error_listing_the_registry(tmp_path):
    with pytest.raises(settings.SettingsError) as error:
        load(tmp_path, '[agent]\nadapter = "nope"\n')
    text = str(error.value)
    assert "agent.adapter" in text and all(name in text for name in agents.NAMES) and str(tmp_path / "engine.toml") in text


def test_the_registry_holds_the_three_adapters():
    assert set(agents.NAMES) == {"hermes", "claude", "codex"}


@pytest.mark.parametrize("model,flag", [("claude:sonnet", "bypassPermissions"), ("codex:terra", "danger-full-access")])
def test_a_writing_role_gets_its_write_mode(env, model, flag):
    tmp_path, folder = env
    run_agent(tmp_path, folder, "", "worker", model)
    assert flag in (argv_of(tmp_path) if model.startswith("claude") else [codex_sandbox(tmp_path)])


def codex_sandbox(tmp_path):
    return next(m for m in codex_client.log(tmp_path)[1:] if m.get("method") == "thread/start")["params"]["sandbox"]


@pytest.mark.parametrize("model,flag", [("claude:sonnet", "acceptEdits"), ("codex:terra", "workspace-write")])
def test_a_read_only_role_gets_its_read_mode(env, monkeypatch, model, flag):
    tmp_path, folder = env
    (tmp_path / "client.toml").write_text(claude_client.install(tmp_path, monkeypatch, {"verdict": "go", "data": {}})
                                          + codex_client.install(tmp_path, monkeypatch, {"verdict": "go", "data": {}}))      # the reviewer's verdicts
    run_agent(tmp_path, folder, "", "reviewer", model)
    assert flag in (argv_of(tmp_path) if model.startswith("claude") else [codex_sandbox(tmp_path)])


def test_codex_modes_and_policy_are_settings(env):
    tmp_path, folder = env
    client = tmp_path / "client.toml"
    client.write_text(client.read_text() + 'write_mode = "workspace-write"\napproval_policy = { granular = { rules = true } }\n')     # the keys of the fake's table
    run_agent(tmp_path, folder, "", "worker", "codex:terra")
    started = next(m for m in codex_client.log(tmp_path)[1:] if m.get("method") == "thread/start")["params"]
    assert started["sandbox"] == "workspace-write" and started["approvalPolicy"] == {"granular": {"rules": True}}


@pytest.mark.parametrize("text,key", [
    ('[providers.claude]\nprofile = "x"\n', "agents.hermes.profiles.claude"),
    ('[agent]\ncommand = "x"\n', "agents.hermes.command"),
    ('[agent]\nchat = "x"\n', "agents.hermes.chat"),
])
def test_an_old_key_is_an_error_naming_the_new_one(tmp_path, text, key):
    with pytest.raises(settings.SettingsError) as error:
        load(tmp_path, text)
    assert key in str(error.value) and str(tmp_path / "engine.toml") in str(error.value)


def test_command_lines_are_machine_only(tmp_path, monkeypatch):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    (tmp_path / "cfg" / "engine").mkdir(parents=True)
    (tmp_path / "cfg" / "engine" / "r.toml").write_text('[agents.claude]\ncommand = "rm"\n')
    (tmp_path / "machine.toml").write_text(f'config_repo = "{tmp_path / "cfg"}"\n')
    with pytest.raises(settings.SettingsError, match="agents.claude.command.*machine"):
        settings.load("r", machine_file=tmp_path / "machine.toml", shipped=shipped.DIR)


# the session parsers, on the output recorded from one real run of each CLI

def lines(name):
    return (FIXTURES / name).read_text().splitlines()


def test_each_adapter_reads_the_session_id_of_its_recorded_output():
    assert readers_of("claude")[0](lines("claude_stream.jsonl")) == OLD_CLAUDE_SESSION
    assert readers_of("codex")[0](lines("codex_stream.jsonl")) == OLD_CODEX_SESSION
    assert readers_of("hermes")[0](lines("hermes_stream.jsonl")) == OLD_HERMES_SESSION


@pytest.mark.parametrize("parser", [readers_of("claude")[0], readers_of("codex")[0], readers_of("hermes")[0]])
def test_no_session_in_the_output_is_none(parser):
    assert parser(["not json", "[1]", '{"type": "x"}', ""]) is None


# the chat commands

def test_chat_commands_come_from_the_adapters_tables(tmp_path):
    claude, codex = load(tmp_path, '[agent]\nadapter = "claude"\n'), load(tmp_path, '[agent]\nadapter = "codex"\n')
    assert agents.chat_argv(claude, "claude:sonnet", "S1") == ["claude", "--resume", "S1"]
    assert agents.chat_argv(codex, "codex:terra", "S1") == ["codex", "resume", "S1"]


def test_chat_env_is_the_adapters_env(tmp_path):
    loaded = load(tmp_path, '[agent]\nadapter = "claude"\n')
    assert agents.agent_env(loaded, "claude:sonnet") == {"CLAUDE_CONFIG_DIR": str(Path("~/.claude").expanduser())}
    assert agents.agent_env(loaded, "codex:terra") == {}


# one adapter per provider

def test_the_shipped_fallback_model_runs_on_its_own_providers_adapter(env):
    tmp_path, folder = env
    result, argv = run_agent(tmp_path, folder, "", "worker", "codex:terra")
    assert result["session"] == CODEX_SESSION and argv[-1] == "app-server"


@hermes_client.needs_gateway
def test_a_provider_agent_setting_chooses_its_adapter(env):
    tmp_path, folder = env
    result, argv = run_agent(tmp_path, folder, '[providers.codex]\nagent = "hermes"\n', "worker", "codex:terra")
    assert result["session"] == HERMES_SESSION and argv[:2] == ["-p", "codex"] and hermes_client.sent("session.create")[0]["profile"] == "codex"


def test_a_handle_is_read_by_the_adapter_that_started_it(env):
    tmp_path, folder = env
    loaded = load(tmp_path, "")
    agent = agents.connect(loaded)
    handles = [agent.start(spec(loaded, "worker", model, folder, "go")) for model in ("claude:sonnet", "codex:terra")]
    for handle in handles:
        for _ in range(200):
            if agent.poll(handle) == "finished":
                break
            time.sleep(0.05)
    assert [agent.result(handle)["session"] for handle in handles] == [CLAUDE_SESSION, CODEX_SESSION]
    assert agent.of(handles[0]).__class__.__name__ == "AdapterAgent" and agent.of(handles[1]).__class__.__name__ == "AdapterAgent"
    assert agent.of(handles[0]) is not agent.of(handles[1])
    assert agent.poll("nope") == "unknown"


def test_chat_of_a_model_uses_its_providers_adapter(tmp_path):
    loaded = load(tmp_path, "")
    assert agents.chat_argv(loaded, "codex:terra", "S1") == ["codex", "resume", "S1"]
    assert agents.agent_env(loaded, "codex:terra") == {}


# token usage of a run, read from the recorded output (the fixtures are lines of real `out.jsonl` files)

USAGE = FIXTURES / "usage"


def usage_lines(name):
    return (USAGE / name).read_text().splitlines()


def test_claude_usage_of():
    assert readers_of("claude")[1](usage_lines("claude.jsonl")) == {
        "input": 24, "output": 4473, "cache_read": 547237, "cache_write": 49240, "reasoning": 1522}


def test_usage_missing_fields_zero():
    zero = {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0, "reasoning": 0}
    assert readers_of("claude")[1](['{"type":"result","usage":{}}']) == zero
    assert readers_of("codex")[1](['{"type":"turn.completed","usage":{"output_tokens":3}}']) == {**zero, "output": 3}


def test_usage_malformed_lines_skipped():
    good = usage_lines("claude.jsonl")[0]
    assert readers_of("claude")[1](["not json", "[1]", good, '{"type":"result","usage":'])["output"] == 4473
    assert readers_of("codex")[1](["{", '{"type":"turn.completed","usage":5}', '{"type":"turn.completed","usage":{"output_tokens":3}}'])["output"] == 3


@pytest.mark.parametrize("parser", [readers_of("claude")[1], readers_of("codex")[1]])
def test_usage_none_without_event(parser):
    assert parser(["not json", '{"type":"x"}', ""]) is None


def test_hermes_usage_none():
    assert readers_of("hermes")[1](usage_lines("claude.jsonl")) is None


def test_result_carries_usage_of_the_output(env):
    tmp_path, folder = env
    found, _ = run_agent(tmp_path, folder, "", "worker", "claude:sonnet")
    assert found["usage"]["output"] == 7


def test_cached_result_without_usage(env):
    tmp_path, folder = env
    adapter = processes.ProcessAgent("true", readers_of("claude")[0], readers_of("claude")[1], state=processes.STATE)
    home = processes.STATE / "old"
    home.mkdir(parents=True)
    old = '{"verdict": "done", "data": {}, "session": "s"}'
    (home / "result.json").write_text(old)
    assert adapter.result("old").get("usage") is None
    assert (home / "result.json").read_text() == old


# ---- stopping a running task: the launch protocol and ownership (C5)

import json
import signal
import subprocess

from vataga.engine.adapters.command_check import CommandCheck


def until(condition, seconds=10):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if found := condition():
            return found
        time.sleep(0.03)
    raise AssertionError("the condition did not come true")


class Clock:
    def __init__(self):
        self.now = time.time()

    def __call__(self):
        return self.now


@pytest.fixture
def runner(tmp_path):
    """A `ProcessAgent` running `sh -c <prompt>`, and a `CommandCheck`, on a state folder of the test; every process is killed at the end."""
    folder = tmp_path / "work"
    folder.mkdir()
    made = []

    def make(kind="agent", **options):
        found = (processes.ProcessAgent("sh -c {prompt}", lambda lines: None, state=tmp_path / "agents", **options) if kind == "agent"
                 else CommandCheck(state=tmp_path / "checks", **options))
        made.append(found)
        return found

    make.folder, make.tmp = folder, tmp_path
    yield make
    for found in made:
        for home in found.state.glob("*"):
            info = json.loads(next(home.glob("*.json")).read_text()) if list(home.glob("*.json")) else {}
            if info.get("run_token"):
                owned = processes.owned(info["run_token"])
                for fd in owned.fds:
                    signal.pidfd_send_signal(fd, signal.SIGKILL)
                owned.close()


def start(found, handle, command, folder):
    if isinstance(found, CommandCheck):
        return found.start(handle, folder, command)
    return found.start_spec(agents.spec_of(load(found.state.parent), None, "worker", "p:m", str(folder), command, "medium"), handle=handle)


def info_of(found, handle):
    return json.loads(next((found.state / handle).glob("*.json")).read_text())


def crash_after_spawn(monkeypatch):
    def die(*args, **kwargs):
        raise KeyboardInterrupt("the engine died between the process and its record")
    monkeypatch.setattr(processes, "record_started", die)


@pytest.mark.parametrize("kind", ["agent", "check"])
def test_agent_crash_between_spawn_and_pid(runner, monkeypatch, kind):           # also the check's: `test_check_crash_between_spawn_and_pid`
    clock = Clock()
    found = runner(kind, launch_wait=1, launch_grace=1, clock=clock)
    marker = runner.tmp / "ran"
    crash_after_spawn(monkeypatch)
    with pytest.raises(KeyboardInterrupt):
        start(found, "h", f"touch {marker}", runner.folder)
    monkeypatch.undo()
    token = info_of(found, "h")["run_token"]
    assert info_of(found, "h")["pid"] is None and found.poll("h") == "running"
    assert found.stop("h") == "signalled"                       # in the window a Stop waits it out, never `gone`
    until(lambda: not processes.owned(token).fds)               # the wrapper saw no `go` and exited by itself
    assert not marker.exists()                                  # without running the command
    clock.now += 1.9
    assert found.poll("h") == "running" and found.stop("h") == "signalled"
    clock.now += 0.2
    assert found.poll("h") == "finished" and found.stop("h") == "gone"


def test_check_crash_between_spawn_and_pid(runner, monkeypatch):
    test_agent_crash_between_spawn_and_pid(runner, monkeypatch, "check")


def test_launch_deadline_is_settings(env):
    tmp_path, _ = env
    loaded = load(tmp_path, "[daemon]\nlaunch_wait = 2\nlaunch_grace = 1\n")
    agent = agents.connect(loaded).adapter("claude")
    assert (agent.launch_wait, agent.launch_grace) == (2, 1)
    assert (agents.connect(load(tmp_path, "")).adapter("claude").launch_wait, agents.connect(load(tmp_path, "")).adapter("claude").launch_grace) == (30, 5)
    clock = Clock()
    agent.clock = clock
    home = agent.state / "h"
    home.mkdir(parents=True)
    processes.write_json(home / "agent.json", {"pid": None, "started": None, "folder": "/x", "created": clock(), "run_token": "t",
                                               "launch_wait": 2, "launch_grace": 1})
    clock.now += 2.9
    assert agent.poll("h") == "running"
    clock.now += 0.2
    assert agent.poll("h") == "finished"        # after launch_wait + launch_grace, with no exit: lost, a retry is safe


def test_launch_env_kept(runner, monkeypatch):
    monkeypatch.setenv("FROM_DAEMON", "d")
    agent = runner("agent", env={"AGENT_VAR": "{role}"})
    out = runner.tmp / "env.txt"
    handle = start(agent, "a", f'echo "$AGENT_VAR $AGENT_DIR $FROM_DAEMON $VATAGA_RUN" > {out}', runner.folder)
    until(lambda: agent.poll(handle) == "finished")
    token = info_of(agent, "a")["run_token"]
    assert out.read_text().split() == ["worker", str(agent.state / "a"), "d", token]
    assert (agent.state / "a" / "exit").read_text() == "0"
    assert agent.result("a")["verdict"] == "failed"       # it left no result.json, as before: only the exit file is read
    check = runner("check")
    out2 = runner.tmp / "env2.txt"
    start(check, "c", f'echo "$RUN_DIR $VATAGA_RUN" > {out2}', runner.folder)
    until(lambda: check.poll("c") == "finished")
    assert out2.read_text().split() == [str(check.state / "c"), info_of(check, "c")["run_token"]]
    assert check.result("c")["exit"] == 0
    other = processes.ProcessAgent("sh -c {prompt}", lambda lines: None, state=agent.state)       # a new engine reads the same run
    assert other.poll(handle) == "finished" and other.stop(handle) == "gone"


def test_wrapper_owned_while_waiting_for_go_and_between_children(runner, monkeypatch):    # `test_wrapper_owned_while_waiting_for_go` and `..._between_children`
    seen = {}

    def without_go(home, info, process, name):
        processes.write_json(home / name, {**info, "pid": process.pid, "pgid": process.pid, "started": processes.process_start(process.pid)})
    monkeypatch.setattr(processes, "record_started", without_go)
    agent = runner("agent", launch_wait=30)
    start(agent, "w", "true", runner.folder)
    token = info_of(agent, "w")["run_token"]
    wrapper_pid = info_of(agent, "w")["pid"]
    assert b"VATAGA_RUN=" + token.encode() in Path(f"/proc/{wrapper_pid}/environ").read_bytes()      # in /proc while it waits for `go`
    assert agent.stop("w") == "signalled"
    until(lambda: agent.stop("w") == "gone")
    monkeypatch.undo()
    handle = start(agent, "b", "sleep 0.4; sleep 60", runner.folder)       # between two child commands the shell is still the owner
    token = info_of(agent, "b")["run_token"]
    time.sleep(0.2)
    pids = {Path(f"/proc/{pid}").name for pid in [info_of(agent, "b")["pid"]]}
    assert any(str(info_of(agent, "b")["pid"]) in pids for _ in [0]) and processes.owned(token).fds
    assert agent.stop(handle) == "signalled"
    until(lambda: agent.stop(handle) == "gone")
    assert not processes.owned(token).fds


def test_signal_never_hits_reused_pid(runner, monkeypatch):
    agent = runner("agent")
    handle = start(agent, "r", "sleep 60", runner.folder)
    sent = []
    real = signal.pidfd_send_signal

    def spy(fd, sig, *rest):
        sent.append(sig)
        return real(fd, sig, *rest)
    monkeypatch.setattr(signal, "pidfd_send_signal", spy)
    monkeypatch.setattr(os, "kill", lambda *a: pytest.fail("a signal by pid number"))
    monkeypatch.setattr(os, "killpg", lambda *a: pytest.fail("a signal to a group"))
    token = info_of(agent, "r")["run_token"]
    found = processes.owned(token)               # discovered
    process = agent.children[handle]
    real(found.fds[0], signal.SIGKILL)           # it exits between discovery and the signal
    process.wait()
    for fd in found.fds:
        with pytest.raises(ProcessLookupError):
            signal.pidfd_send_signal(fd, signal.SIGTERM)       # the pidfd names that very process: no other one can get it
    found.close()
    assert agent.stop(handle) in ("gone", "signalled") and all(sig in (signal.SIGTERM, signal.SIGKILL) for sig in sent)


def test_setsid_child_owned(runner):
    for kind in ("agent", "check"):
        found = runner(kind)
        marker = runner.tmp / f"pid-{kind}"
        handle = start(found, kind, f"setsid sh -c 'echo $$ > {marker}; exec sleep 60' &", runner.folder)
        until(lambda: marker.exists() and marker.read_text().strip())
        until(lambda: found.poll(handle) == "finished")      # the leader is gone, the setsid child lives on
        child = int(marker.read_text())
        assert processes.process_start(child) is not None
        assert found.stop(handle) == "signalled"
        until(lambda: processes.process_start(child) is None or found.stop(handle) == "gone")
        assert found.stop(handle) == "gone"
        # after a restart: a new adapter object reads the same state
        marker2 = runner.tmp / f"pid2-{kind}"
        handle = start(found, kind + "2", f"setsid sh -c 'echo $$ > {marker2}; exec sleep 60' &", runner.folder)
        until(lambda: marker2.exists() and marker2.read_text().strip())
        again = runner(kind)
        again.state = found.state
        assert again.stop(handle) == "signalled"
        until(lambda: again.stop(handle) == "gone")


def test_stop_signals_group_and_forces_after_grace(runner):
    agent = runner("agent")
    handle = start(agent, "g", "sleep 60 & sleep 60", runner.folder)
    token = info_of(agent, "g")["run_token"]
    until(lambda: len(processes.owned(token).fds) >= 3)
    assert agent.stop(handle) == "signalled"
    until(lambda: agent.stop(handle) == "gone")
    handle = start(agent, "f", "trap '' TERM; sleep 60 & wait", runner.folder)       # a child that ignores SIGTERM
    token = info_of(agent, "f")["run_token"]
    time.sleep(0.3)
    assert agent.stop(handle) == "signalled"
    time.sleep(0.3)
    assert processes.owned(token).fds                                   # SIGTERM did not end the shell
    assert agent.stop(handle, force=True) == "signalled"
    until(lambda: agent.stop(handle) == "gone")


def test_stop_dead_leader_child_survives(runner):
    agent = runner("agent")
    handle = start(agent, "d", "sleep 60 &", runner.folder)          # the leader exits at once, its child lives
    until(lambda: agent.poll(handle) == "finished")
    token = info_of(agent, "d")["run_token"]
    assert processes.owned(token).fds
    assert agent.stop(handle) == "signalled"
    until(lambda: agent.stop(handle) == "gone")


def test_stop_unknown_ownership(runner, monkeypatch):
    agent = runner("agent")
    handle = start(agent, "u", "sleep 60", runner.folder)
    token = info_of(agent, "u")["run_token"]
    real = processes.environ_of
    leader = info_of(agent, "u")["pid"]

    def unreadable(pid):
        if pid == leader:
            raise PermissionError(pid)
        return real(pid)
    monkeypatch.setattr(processes, "environ_of", unreadable)
    assert agent.stop(handle) == "unknown"
    monkeypatch.undo()
    assert processes.owned(token).fds                  # nothing was signalled
    assert agent.stop(handle) == "signalled"


def test_stop_after_pgid_reused(runner):
    agent = runner("agent")
    handle = start(agent, "p", "true", runner.folder)
    until(lambda: agent.poll(handle) == "finished")
    pgid = info_of(agent, "p")["pgid"]
    stranger = subprocess.Popen(["sleep", "60"], start_new_session=True)       # an unrelated process
    try:
        info = info_of(agent, "p")
        processes.write_json(agent.state / "p" / "agent.json", {**info, "pgid": stranger.pid, "pid": stranger.pid})
        assert pgid != stranger.pid
        assert agent.stop(handle) == "gone"
        assert stranger.poll() is None                 # not signalled
    finally:
        stranger.kill()
        stranger.wait()


@pytest.fixture(autouse=True)
def no_real_cgroup(tmp_path, monkeypatch):
    """No test reads the engine's real service cgroup (where other runs live): by default there is none; `fake_cgroup` makes one."""
    monkeypatch.setattr(processes, "SELF_CGROUP", tmp_path / "no-self-cgroup")
    monkeypatch.setattr(processes, "CGROUP_ROOT", tmp_path / "no-cgroup-root")


def fake_cgroup(tmp_path, monkeypatch, pids):
    own = tmp_path / "self-cgroup"
    own.write_text("0::/user.slice/user@1000.service/app.slice/vataga-engine.service\n")
    procs = tmp_path / "root" / "user.slice/user@1000.service/app.slice/vataga-engine.service"
    procs.mkdir(parents=True)
    monkeypatch.setattr(processes, "SELF_CGROUP", own)
    monkeypatch.setattr(processes, "CGROUP_ROOT", tmp_path / "root")
    file = procs / "cgroup.procs"
    file.write_text("".join(f"{pid}\n" for pid in [os.getpid(), *pids]))        # the format read from the live service: one pid a line
    return file


def old_handle(agent, name, pid):
    home = agent.state / name
    home.mkdir(parents=True, exist_ok=True)
    processes.write_json(home / "agent.json", {"pid": pid, "started": processes.process_start(pid), "folder": "/x", "role": "worker", "model": "p:m"})


def test_old_handle_drained(runner, monkeypatch):                # and `test_old_handle_setsid_child`
    agent = runner("agent")
    env = {k: v for k, v in os.environ.items() if k != processes.TOKEN_ENV}
    survivor = runner.tmp / "survivor"
    leader = subprocess.Popen(["sh", "-c", f"sleep 0.8 & setsid sh -c 'echo $$ > {survivor}; exec sleep 60' & wait"], env=env, start_new_session=True)
    old_handle(agent, "o", leader.pid)
    time.sleep(0.3)
    stray = subprocess.Popen(["sleep", "60"], env=env, start_new_session=True)       # an old child in another session
    cgroup = fake_cgroup(runner.tmp, monkeypatch, [leader.pid, stray.pid])
    try:
        assert agent.stop("o") == "signalled" and leader.poll() is None and stray.poll() is None       # drained, nothing signalled
        leader.kill()
        leader.wait()
        assert agent.stop("o") == "unknown"                  # the leader is gone but an old process of the service lives
        assert stray.poll() is None
        stray.kill()
        stray.wait()
        cgroup.write_text(f"{os.getpid()}\n")
        assert agent.stop("o") == "gone"                     # only the daemon in the cgroup: every old process is gone
        token_child = subprocess.Popen(["sleep", "5"], env={**env, processes.TOKEN_ENV: "x"})
        cgroup.write_text(f"{os.getpid()}\n{token_child.pid}\n")
        assert agent.stop("o") == "gone"                     # a token process is a launch of the new kind: not an old one
        token_child.kill()
        token_child.wait()
        monkeypatch.setattr(processes, "SELF_CGROUP", runner.tmp / "missing")
        assert agent.stop("o") == "unknown"                  # no readable service cgroup
    finally:
        for process in (leader, stray):
            process.kill()
            process.wait()
        if survivor.exists() and survivor.read_text().strip():
            try:
                os.kill(int(survivor.read_text()), signal.SIGKILL)       # the one process this test started itself
            except ProcessLookupError:
                pass


def test_old_handle_of_a_check_is_the_same(runner, monkeypatch):
    check = runner("check")
    env = {k: v for k, v in os.environ.items() if k != processes.TOKEN_ENV}
    leader = subprocess.Popen(["sleep", "60"], env=env, start_new_session=True)
    home = check.state / "o"
    home.mkdir(parents=True)
    processes.write_json(home / "run.json", {"pid": leader.pid, "started": processes.process_start(leader.pid), "folder": "/x", "command": "x"})
    fake_cgroup(runner.tmp, monkeypatch, [leader.pid])
    try:
        assert check.stop("o") == "signalled" and leader.poll() is None
    finally:
        leader.kill()
        leader.wait()
    assert check.stop("o") == "gone"


def output_of(found, handle):
    home = found.state / handle
    deadline = time.time() + 10
    while not (home / "exit").exists() and time.time() < deadline:
        found.poll(handle)
        time.sleep(0.05)
    return (home / ("out.jsonl" if (home / "out.jsonl").exists() else "out.txt")).read_text().strip()


def test_role_gets_tmpdir_in_state(runner):
    found = runner()
    start(found, "h", "echo $TMPDIR", runner.folder)
    wanted = adapter_agent.tmp_of(state_root(), str(runner.folder))
    assert not str(wanted).startswith(str(runner.folder.resolve()))
    assert output_of(found, "h") == str(wanted)
    assert wanted.is_dir()


def test_configured_tmpdir_cannot_override_state(runner):
    found = runner(env={"TMPDIR": "/var/custom"})
    start(found, "h", "echo $TMPDIR", runner.folder)
    assert output_of(found, "h") == str(adapter_agent.tmp_of(state_root(), str(runner.folder)))


def test_live_values_cannot_override_tmpdir(runner):
    found = runner()
    found.start("worker", "p:m", str(runner.folder), "echo $TMPDIR", handle="h", env={"TMPDIR": "/var/custom"})
    assert output_of(found, "h") == str(adapter_agent.tmp_of(state_root(), str(runner.folder)))


def test_command_check_tmpdir_in_state(runner):
    found = runner("check", env={"TMPDIR": "/var/custom"})
    start(found, "h", "echo $TMPDIR", runner.folder)
    assert output_of(found, "h") == str(adapter_agent.tmp_of(state_root(), str(runner.folder)))


def test_no_engine_file_in_worktree(runner):
    """A role run (with its result), a chat turn, a command check leave the worktree's status as it was."""
    subprocess.run(["git", "init", "-q", str(runner.folder)], check=True)

    def status():
        return subprocess.run(["git", "-C", str(runner.folder), "status", "--ignored", "--porcelain"], capture_output=True, text=True).stdout
    before = status()
    role = runner()
    start(role, "r", "mkdir -p .vataga && echo '{\"verdict\": \"done\", \"data\": {}}' > .vataga/result.json; touch $TMPDIR/x", runner.folder)
    output_of(role, "r")
    role.result("r")
    assert status() == before, "role run"
    chat = runner()
    chat.start_spec(agents.spec_of(load(chat.state.parent), None, "worker", "p:m", str(runner.folder), "touch $TMPDIR/chat", "medium", kind="chat"),
                    handle="t")
    output_of(chat, "t")
    assert status() == before, "chat turn"
    check = runner("check")
    start(check, "c", "touch $TMPDIR/y", runner.folder)
    output_of(check, "c")
    assert status() == before, "command check"
    # the command node is driven through command_node.run in tests/engine/test_command_node.py::test_command_node_leaves_worktree_as_it_was
    assert (adapter_agent.tmp_of(state_root(), str(runner.folder)) / "x").exists()
    assert not (runner.folder / ".vataga").exists()


# the port takes a RunSpec

def test_agents_registry_names_only(tmp_path, monkeypatch):
    import sys
    for module in ("claude_agent", "codex_agent", "hermes_agent"):
        monkeypatch.setitem(sys.modules, f"vataga.engine.adapters.{module}", None)     # an import of one fails
    loaded = load(tmp_path, '[agent]\nadapter = "codex"\n')
    assert agents.NAMES == ("claude", "codex", "hermes")
    for name in agents.NAMES:
        assert isinstance(agents.build(loaded, name, state=tmp_path / "state"), processes.ProcessAgent)
    with pytest.raises(settings.SettingsError, match="agent.adapter"):
        agents.build(loaded, "nope")


def stored_home(state, handle, folder, model, mark=None):
    home = state / handle
    home.mkdir(parents=True)
    (home / "agent.json").write_text(json.dumps({"pid": None, "folder": str(folder), "role": "worker", "model": model,
                                                 **({"adapter": mark} if mark else {})}))
    (home / "out.jsonl").write_text((FIXTURES / "claude_stream.jsonl").read_text())
    (home / "exit").write_text("0")
    (folder / ".vataga").mkdir(exist_ok=True)
    (folder / ".vataga" / "result.json").write_text('{"verdict": "done", "data": {}}')
    return home


def test_unmarked_home_read_with_legacy_readers(env):
    tmp_path, folder = env
    stored_home(processes.STATE, "old", folder, "claude:sonnet")
    routed = agents.connect(load(tmp_path))
    assert routed.result("old")["session"] == OLD_CLAUDE_SESSION


def test_old_home_read_by_its_starter(env):
    tmp_path, folder = env
    loaded = load(tmp_path)
    routed = agents.connect(loaded)
    stored_home(processes.STATE, "old", folder, "claude:sonnet")
    assert type(routed.of("old")) is processes.ProcessAgent and routed.of("old").adapter == "claude"
    routed = agents.connect(load(tmp_path, '[providers.hermes]\nagent = "hermes"\n'))
    stored_home(processes.STATE, "named", folder, "hermes:m")                      # a hermes home of the command path: no mark
    assert type(routed.of("named")) is processes.ProcessAgent and routed.of("named").adapter == "hermes"
    from vataga.engine.adapter_agent import AdapterAgent
    for name in ("claude", "codex", "hermes"):                                      # every client has an adapter program
        stored_home(processes.STATE, f"new-{name}", folder, f"{name}:m", mark=name)
        assert isinstance(routed.of(f"new-{name}"), AdapterAgent)


def test_hermes_run_started_before_switch_read_by_process_agent(env):
    """A Hermes home of the command path (no `adapter` mark, `out.jsonl`, a result file in the folder) is read by the reader that started it."""
    tmp_path, folder = env
    home = stored_home(processes.STATE, "old", folder, "hermes:m")
    (home / "out.jsonl").write_text((FIXTURES / "hermes_stream.jsonl").read_text())
    (folder / ".vataga" / "result.json").write_text('{"verdict": "done", "data": {"n": 2}}')
    agent = agents.connect(load(tmp_path, '[providers.hermes]\nagent = "hermes"\n'))
    assert type(agent.of("old")) is processes.ProcessAgent and agent.of("old").adapter == "hermes" and agent.poll("old") == "finished"
    assert agent.result("old")["data"] == {"n": 2} and agent.result("old")["session"] == OLD_HERMES_SESSION


def test_command_role_result_leaves_worktree_clean(runner):
    subprocess.run(["git", "init", "-q", str(runner.folder)], check=True)
    agent = runner()
    start(agent, "role", "mkdir -p .vataga; echo '{\"verdict\":\"done\",\"data\":{}}' > .vataga/result.json", runner.folder)
    output_of(agent, "role")
    assert agent.result("role")["verdict"] == "done"
    status = subprocess.run(["git", "-C", str(runner.folder), "status", "--ignored", "--porcelain"], capture_output=True, text=True, check=True)
    assert status.stdout == ""


def test_stored_result_cleans_up_after_interruption(env):
    tmp_path, folder = env
    home = stored_home(processes.STATE, "interrupted", folder, "claude:sonnet")
    (home / "result.json").write_text('{"verdict":"done","data":{},"session":null,"usage":null}')
    (folder / ".vataga" / "user.txt").write_text("keep")
    agent = processes.ProcessAgent("", lambda lines: None, state=processes.STATE)
    assert agent.result("interrupted")["verdict"] == "done"
    assert not (folder / ".vataga" / "result.json").exists()
    assert (folder / ".vataga" / "user.txt").read_text() == "keep"


def test_stopped_command_removes_result_after_process_gone(runner):
    agent = runner()
    start(agent, "role", "mkdir -p .vataga; echo '{\"verdict\":\"done\",\"data\":{}}' > .vataga/result.json; sleep 30", runner.folder)
    until(lambda: (runner.folder / ".vataga" / "result.json").exists())
    until(lambda: agent.stop("role") == "gone")
    assert not (runner.folder / ".vataga" / "result.json").exists()


def test_result_again_does_not_remove_a_newer_run_result(runner):
    agent = runner()
    start(agent, "a", "mkdir -p .vataga; echo '{\"verdict\":\"done\",\"data\":{\"run\":\"a\"}}' > .vataga/result.json", runner.folder)
    output_of(agent, "a")
    assert agent.result("a")["data"] == {"run": "a"}                     # the fresh read stores it and removes the worktree file
    assert not (runner.folder / ".vataga" / "result.json").exists()
    start(agent, "b", "mkdir -p .vataga; echo '{\"verdict\":\"done\",\"data\":{\"run\":\"b\"}}' > .vataga/result.json", runner.folder)
    output_of(agent, "b")                                                # the newer run writes its own result file and finishes
    assert agent.result("a")["data"] == {"run": "a"}                     # the stored result is returned again
    assert json.loads((runner.folder / ".vataga" / "result.json").read_text())["data"] == {"run": "b"}   # the newer run's file is untouched


def test_stop_of_an_older_run_keeps_a_newer_run_result(runner):
    agent = runner()
    start(agent, "a", "mkdir -p .vataga; echo '{\"verdict\":\"done\",\"data\":{\"run\":\"a\"}}' > .vataga/result.json", runner.folder)
    output_of(agent, "a")
    start(agent, "b", "mkdir -p .vataga; echo '{\"verdict\":\"done\",\"data\":{\"run\":\"b\"}}' > .vataga/result.json", runner.folder)
    output_of(agent, "b")                                                # B's start removed A's file; B wrote its own and finished
    until(lambda: agent.stop("a") == "gone")
    assert json.loads((runner.folder / ".vataga" / "result.json").read_text())["data"] == {"run": "b"}   # B's file is untouched


def test_fresh_result_of_older_run_preserves_newer_result(runner):
    agent = runner()
    start(agent, "a", "mkdir -p .vataga; echo '{\"verdict\":\"done\",\"data\":{\"run\":\"a\"}}' > .vataga/result.json", runner.folder)
    output_of(agent, "a")
    start(agent, "b", "mkdir -p .vataga; echo '{\"verdict\":\"done\",\"data\":{\"run\":\"b\"}}' > .vataga/result.json", runner.folder)
    output_of(agent, "b")
    assert agent.result("a")["verdict"] == "failed"
    assert agent.result("b")["data"] == {"run": "b"}


def test_result_file_stays_until_the_stored_result_is_durable(runner, monkeypatch):
    agent = runner()
    start(agent, "a", "mkdir -p .vataga; echo '{\"verdict\":\"done\",\"data\":{\"run\":\"a\"}}' > .vataga/result.json", runner.folder)
    output_of(agent, "a")
    real = processes.os.replace
    monkeypatch.setattr(processes.os, "replace", lambda *a: (_ for _ in ()).throw(OSError("crash")))
    with pytest.raises(OSError):
        agent.result("a")                                                # the engine dies before the result is stored
    assert (runner.folder / ".vataga" / "result.json").exists()          # so the file is still there to read
    monkeypatch.setattr(processes.os, "replace", real)
    assert agent.result("a")["data"] == {"run": "a"}                     # the restarted engine reads it
    assert not (runner.folder / ".vataga" / "result.json").exists()


def test_start_waits_for_the_folder_cleanup_of_an_older_run(runner):
    import threading
    agent = runner()
    started = threading.Event()
    with agent.folder_lock(runner.folder):                               # an older run's result read or stop is in progress
        thread = threading.Thread(target=lambda: (start(agent, "b", "true", runner.folder), started.set()))
        thread.start()
        assert not started.wait(0.5)                                     # the newer start does not clear or claim the file yet
    thread.join(5)
    assert started.is_set()
