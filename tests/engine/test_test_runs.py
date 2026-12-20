"""The machine's test queue, the tool and a repository's suites config in every run (vataga/engine/test_runs.py)."""
import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from vataga import shipped
from vataga.engine import agents as agents_module
from vataga.engine import isolation, processes, settings, test_runs
from vataga.engine.adapters import command_check
from vataga.engine.adapters.command_check import CommandCheck
from vataga.engine.run import command_runner

REPO = "acme/app"
BASE = f'[repositories."{REPO}"]\npath = "/x"\n'


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    monkeypatch.setattr(processes, "STATE", tmp_path / "agents")
    monkeypatch.setattr(command_check, "STATE", tmp_path / "checks")
    for name in list(os.environ):
        if name.startswith(test_runs.DROPPED):
            monkeypatch.delenv(name)
    return tmp_path / "home"


def load(tmp_path, text="", repository=None):
    return settings.load(repository, tmp_path / "machine.toml", BASE + text, shipped=shipped.DIR)


def seen(tmp_path):
    return (tmp_path / "work" / "seen.txt").read_text().splitlines()


def wait(runner, handle):
    deadline = time.time() + 60
    while runner.poll(handle) != "finished":
        assert time.time() < deadline
        time.sleep(0.05)


def agent_run(tmp_path, loaded, **more):
    from vataga.engine import processes as p
    (tmp_path / "work").mkdir(exist_ok=True)
    agent = p.from_settings(loaded, "claude", lambda lines: None, state=tmp_path / "agents", repository=REPO)
    handle = agent.start("worker", "p:m", str(tmp_path / "work"), f"env > {tmp_path}/work/seen.txt", **more)
    wait(agent, handle)
    return handle


SH = '[agents.claude]\ncommand = "sh -c {prompt} sh"\n'


def test_shipped_queue_is_in_the_run_env(tmp_path, home):
    env = test_runs.run_env(load(tmp_path), REPO)
    queue = home / ".local/state/vataga/test-affected.queue"
    assert env[test_runs.QUEUE_VAR] == str(queue)
    assert queue.parent.is_dir()
    assert env[test_runs.RESERVE_VAR] == "8192"


def test_empty_queue_sets_no_queue_and_no_reserve(tmp_path):
    env = test_runs.run_env(load(tmp_path, '[tests]\nqueue = ""\n'), REPO)
    assert test_runs.QUEUE_VAR not in env and test_runs.RESERVE_VAR not in env


def test_relative_queue_is_a_settings_error(tmp_path):
    with pytest.raises(settings.SettingsError) as error:
        load(tmp_path, '[tests]\nqueue = "q.lock"\n')
    assert error.value.path == "tests.queue"


def test_tool_defaults_to_the_engine_source_tree(tmp_path):
    env = test_runs.run_env(load(tmp_path), REPO)
    assert env[test_runs.TOOL_VAR] == str(test_runs.engine_tool_path())
    assert str(test_runs.engine_tool_path()).endswith("tools/test-affected")


def test_tool_that_is_not_executable_is_a_settings_error(tmp_path):
    (tmp_path / "run-tests").write_text("#!/bin/sh\n")
    with pytest.raises(settings.SettingsError) as error:
        load(tmp_path, f'[tests]\ntool = "{tmp_path}/run-tests"\n')
    assert error.value.path == "tests.tool"


def test_tool_of_any_name_is_accepted(tmp_path):
    tool = tmp_path / "run-tests"
    tool.write_text("#!/bin/sh\n")
    tool.chmod(0o755)
    loaded = load(tmp_path, f'[tests]\ntool = "{tool}"\n')
    assert test_runs.tool_path(loaded) == tool
    assert test_runs.run_env(loaded, REPO)[test_runs.TOOL_VAR] == str(tool)


def test_repository_config_is_absolute(tmp_path):
    (tmp_path / "suites.json").write_text("{}")
    loaded = load(tmp_path, f'[repositories."{REPO}".tests]\nconfig = "suites.json"\n')
    assert test_runs.run_env(loaded, REPO)[test_runs.CONFIG_VAR] == str(tmp_path / "suites.json")
    assert test_runs.CONFIG_VAR not in test_runs.run_env(loaded, "other/repo")
    assert test_runs.CONFIG_VAR not in test_runs.run_env(loaded, None)


def test_missing_repository_config_is_a_settings_error(tmp_path):
    with pytest.raises(settings.SettingsError) as error:
        load(tmp_path, f'[repositories."{REPO}".tests]\nconfig = "gone.json"\n')
    assert error.value.path == f"repositories.{REPO}.tests.config"


def test_check_command_sees_the_variables(tmp_path):
    (tmp_path / "work").mkdir()
    check = CommandCheck(state=tmp_path / "checks", env={"A": "1"})
    check.start("h", tmp_path / "work", "env > seen.txt")
    wait(check, "h")
    assert "A=1" in seen(tmp_path)


def test_command_runner_passes_the_run_env(tmp_path):
    loaded = load(tmp_path)
    engine = SimpleNamespace(command=None, loaded=loaded, repository=REPO)
    assert command_runner(engine).env == test_runs.run_env(loaded, REPO)


def test_agent_process_sees_the_variables(tmp_path):
    handle = agent_run(tmp_path, load(tmp_path, SH))
    assert any(line.startswith("TEST_AFFECTED_QUEUE=") for line in seen(tmp_path))


def test_captured_agent_sees_the_variables_and_hides_nothing_of_them(tmp_path):
    handle = agent_run(tmp_path, load(tmp_path, SH), env={"SECRET": "x"})
    lines = seen(tmp_path)
    assert any(line.startswith("TEST_AFFECTED_QUEUE=") for line in lines) and "SECRET=x" in lines
    assert "TEST_AFFECTED_QUEUE" not in (tmp_path / "agents" / handle / "hidden.json").read_text()


POLLUTED = {"TEST_AFFECTED_QUEUE": "/x", "TEST_AFFECTED_CAPACITY": "3", "TEST_AFFECTED_CONFIG": "/y", "VATAGA_HOOK_DATA": "/z"}


def pollute(monkeypatch):
    for name, value in POLLUTED.items():
        monkeypatch.setenv(name, value)


def test_inherited_variables_do_not_reach_a_check(tmp_path, monkeypatch):
    pollute(monkeypatch)
    (tmp_path / "work").mkdir()
    check = CommandCheck(state=tmp_path / "checks", env=test_runs.run_env(load(tmp_path, '[tests]\nqueue = ""\n'), REPO))
    check.start("h", tmp_path / "work", "env > seen.txt")
    wait(check, "h")
    assert not [line for line in seen(tmp_path) if line.split("=")[0] in POLLUTED]


@pytest.mark.parametrize("env", [None, {"SECRET": "x"}])
def test_inherited_variables_do_not_reach_an_agent(tmp_path, monkeypatch, env):
    pollute(monkeypatch)
    agent_run(tmp_path, load(tmp_path, SH + '[tests]\nqueue = ""\n'), **({"env": env} if env else {}))
    assert not [line for line in seen(tmp_path) if line.split("=")[0] in POLLUTED]


def test_agent_env_setting_still_applies(tmp_path):
    agent_run(tmp_path, load(tmp_path, SH + '[agents.claude.env]\nTEST_AFFECTED_CAPACITY = "2"\n'))
    assert "TEST_AFFECTED_CAPACITY=2" in seen(tmp_path)


def test_inherited_drops_by_prefix():
    assert test_runs.inherited({"A": "1", "TEST_AFFECTED_X": "2", "VATAGA_TEST_AFFECTED": "3", "VATAGA_HOOK_DATA": "4"}) == {"A": "1"}


def test_isolated_start_gets_the_filtered_daemon_environment(tmp_path, monkeypatch):
    pollute(monkeypatch)
    calls = []

    def launch(loaded, argv, own, writable, daemon=None, readable=()):
        calls.append((daemon, dict(own)))
        return argv, dict(own)

    monkeypatch.setattr(isolation, "launch", launch)
    (tmp_path / "work").mkdir()
    loaded = load(tmp_path, SH)
    check = CommandCheck(state=tmp_path / "checks", env=test_runs.run_env(loaded, REPO))
    check.start("h", tmp_path / "work", "true", isolate=True)
    wait(check, "h")
    agent = processes.from_settings(loaded, "claude", lambda lines: None, state=tmp_path / "agents", repository=REPO)
    wait(agent, agent.start("worker", "p:m", str(tmp_path / "work"), "true", isolate=True))
    assert len(calls) == 2
    for daemon, own in calls:
        assert daemon is not None and "TEST_AFFECTED_QUEUE" not in daemon and "PATH" in daemon
        assert own["TEST_AFFECTED_QUEUE"] == str(tmp_path / "home/.local/state/vataga/test-affected.queue")
        assert own["TEST_AFFECTED_RESERVE_MIB"] == "8192"


def test_hermes_run_sees_the_variables_and_its_env(tmp_path):
    (tmp_path / "work").mkdir()
    loaded = load(tmp_path, '[agents.hermes]\ncommand = "sh -c {prompt} sh"\n[agents.hermes.env]\nB = "1"\n')
    agent = agents_module.build(loaded, "hermes", state=tmp_path / "agents", repository=REPO)
    wait(agent, agent.start("worker", "p:m", str(tmp_path / "work"), f"env > {tmp_path}/work/seen.txt"))
    lines = seen(tmp_path)
    assert any(line.startswith("TEST_AFFECTED_QUEUE=") for line in lines) and "B=1" in lines


def test_relative_machine_file_produces_absolute_repository_config(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "suites.json").write_text("{}")
    loaded = settings.load(None, Path("machine.toml"), BASE + f'[repositories."{REPO}".tests]\nconfig = "suites.json"\n', shipped=shipped.DIR)
    assert test_runs.run_env(loaded, REPO)[test_runs.CONFIG_VAR] == str(tmp_path / "suites.json")


def test_relative_tool_is_usable_from_the_run_folder(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    tool = tmp_path / "run-tests"
    tool.write_text('#!/bin/sh\nprintf "works" > tool-result\n')
    tool.chmod(0o755)
    loaded = load(tmp_path, '[tests]\ntool = "run-tests"\n')
    (tmp_path / "work").mkdir()
    check = CommandCheck(state=tmp_path / "checks", env=test_runs.run_env(loaded, REPO))
    check.start("h", tmp_path / "work", '"$VATAGA_TEST_AFFECTED"')
    wait(check, "h")
    assert (tmp_path / "work" / "tool-result").read_text() == "works"
