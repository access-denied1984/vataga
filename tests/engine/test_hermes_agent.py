"""The Hermes adapter of the agent port, against a stand-in `hermes` that replays one recorded real run."""
import json
import os
import signal
import time
from pathlib import Path

import pytest

from vataga.engine.adapters.hermes_agent import HermesAgent

FIXTURES = Path(__file__).parent / "fixtures"
SESSION = "local-9ec31811bbfe6f737a0a00fc43e36993ffa817b2195aa9797ef0ad4a0751ac62"


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", f"{FIXTURES}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_LOG", str(tmp_path / "log"))
    folder = tmp_path / "folder"
    folder.mkdir()
    return tmp_path, folder


def agent(tmp_path):
    return HermesAgent(profile_of=lambda provider: f"profile-of-{provider}", state=tmp_path / "state")


def wait_finished(adapter, handle):
    for _ in range(200):
        if adapter.poll(handle) == "finished":
            return
        time.sleep(0.05)
    raise AssertionError("agent did not finish")


def test_verdict_and_session_are_read(env, monkeypatch):
    tmp_path, folder = env
    monkeypatch.setenv("FAKE_RESULT", '{"verdict": "go", "data": {"n": 1}}')
    adapter = agent(tmp_path)
    handle = adapter.start("reviewer", "claude-personal:sonnet", str(folder), "say go", effort="high")
    wait_finished(adapter, handle)
    assert adapter.result(handle) == {"verdict": "go", "data": {"n": 1}, "session": SESSION, "usage": None}
    argv = (tmp_path / "log").read_text().split()
    assert argv == ["-p", "profile-of-claude-personal", "chat", "-Q", "--in", str(folder), "--format", "stream-json",
                    "-m", "sonnet", "--reasoning", "high", "-q", "say", "go"]


def test_prompt_with_spaces_and_quotes_is_one_argument(env, monkeypatch):
    tmp_path, folder = env
    monkeypatch.setenv("FAKE_RESULT", '{"verdict": "go"}')
    adapter = agent(tmp_path)
    handle = adapter.start("reviewer", "p:m", str(folder), 'a "b" $(c) d')
    wait_finished(adapter, handle)
    assert (tmp_path / "log").read_text().strip().endswith('-q a "b" $(c) d')
    assert adapter.result(handle)["data"] == {}


def test_missing_result_file_is_failed(env):
    tmp_path, folder = env
    adapter = agent(tmp_path)
    handle = adapter.start("reviewer", "p:m", str(folder), "x")
    wait_finished(adapter, handle)
    result = adapter.result(handle)
    assert result["verdict"] == "failed" and "result.json" in result["data"]["reason"]
    assert result["session"] == SESSION


@pytest.mark.parametrize("text", ["not json", "[1]", '{"data": {}}', '{"verdict": ""}', '{"verdict": "go", "data": 3}'])
def test_invalid_result_file_is_failed(env, monkeypatch, text):
    tmp_path, folder = env
    monkeypatch.setenv("FAKE_RESULT", text)
    adapter = agent(tmp_path)
    handle = adapter.start("reviewer", "p:m", str(folder), "x")
    wait_finished(adapter, handle)
    assert adapter.result(handle)["verdict"] == "failed"


def test_old_result_file_is_not_this_runs_answer(env):
    tmp_path, folder = env
    (folder / ".vataga").mkdir()
    (folder / ".vataga" / "result.json").write_text('{"verdict": "go"}')
    adapter = agent(tmp_path)
    handle = adapter.start("reviewer", "p:m", str(folder), "x")
    wait_finished(adapter, handle)
    assert adapter.result(handle)["verdict"] == "failed"


def test_killed_agent_is_failed(env, monkeypatch):
    tmp_path, folder = env
    monkeypatch.setenv("FAKE_WAIT", str(tmp_path / "never"))
    monkeypatch.setenv("FAKE_RESULT", '{"verdict": "go"}')
    adapter = agent(tmp_path)
    handle = adapter.start("reviewer", "p:m", str(folder), "x")
    assert adapter.poll(handle) == "running"
    os.killpg(adapter.children[handle].pid, signal.SIGKILL)       # the wrapper and the agent both die
    wait_finished(adapter, handle)
    result = adapter.result(handle)
    assert result["verdict"] == "failed" and "killed" in result["data"]["reason"]


def test_agent_exiting_with_error_is_failed(env, monkeypatch):
    tmp_path, folder = env
    adapter = HermesAgent(command="false {prompt}", state=tmp_path / "state")
    handle = adapter.start("reviewer", "p:m", str(folder), "x")
    wait_finished(adapter, handle)
    assert "code 1" in adapter.result(handle)["data"]["reason"]


def test_engine_restart_mid_run_reads_the_result_once(env, monkeypatch):
    tmp_path, folder = env
    go = tmp_path / "go"
    monkeypatch.setenv("FAKE_WAIT", str(go))
    monkeypatch.setenv("FAKE_RESULT", '{"verdict": "no_go", "data": {"why": "x"}}')
    handle = agent(tmp_path).start("reviewer", "p:m", str(folder), "x")
    restarted = agent(tmp_path)                    # a new engine: no memory of the process
    assert restarted.poll(handle) == "running"
    go.write_text("")
    wait_finished(restarted, handle)
    first = restarted.result(handle)
    assert first == {"verdict": "no_go", "data": {"why": "x"}, "session": SESSION, "usage": None}
    (folder / ".vataga" / "result.json").unlink()      # the stored answer does not depend on the file any more
    assert agent(tmp_path).result(handle) == first
    assert len((tmp_path / "log").read_text().splitlines()) == 1     # the agent ran once


def test_default_command_comes_from_settings():
    from vataga.engine.adapters.hermes_agent import default_command
    assert default_command() == ("hermes -p {profile} chat -Q --in {folder} --format stream-json -m {model} "
                                  "--reasoning {effort} -q {prompt}")


def test_the_engine_names_the_handle_and_the_adapter_keeps_state_under_it(env, monkeypatch):
    tmp_path, folder = env
    monkeypatch.setenv("FAKE_RESULT", '{"verdict": "go"}')
    adapter = agent(tmp_path)
    assert adapter.start("reviewer", "p:m", str(folder), "x", handle="chosen") == "chosen"
    assert (tmp_path / "state" / "chosen" / "agent.json").exists()
    wait_finished(adapter, "chosen")
    with pytest.raises(FileExistsError):
        adapter.start("reviewer", "p:m", str(folder), "x", handle="chosen")


def test_a_handle_the_adapter_never_saw_is_unknown(env):
    tmp_path, folder = env
    assert agent(tmp_path).poll("never-started") == "unknown"


def test_a_start_cut_off_before_the_process_was_recorded_is_a_lost_agent_not_a_running_one(env):
    tmp_path, folder = env
    home = tmp_path / "state" / "cut"
    home.mkdir(parents=True)
    (home / "out.jsonl").write_text("")
    (home / "err.txt").write_text("")
    (home / "agent.json").write_text(json.dumps({"pid": None, "started": None, "folder": str(folder)}))
    adapter = agent(tmp_path)
    assert adapter.poll("cut") == "finished"
    assert adapter.result("cut")["verdict"] == "failed"


# the Hermes profile of an endpoint provider, against a stand-in `hermes` that copies the recorded behaviour of P-L5:
# `profile show` exits 1 for a missing profile, `-p <n> config env-path` prints the profile's `.env`

import subprocess

from vataga import shipped
from vataga.engine import settings
from vataga.engine.adapters import hermes_agent

URL = "http://127.0.0.1:41873/v1"
KEY = "synthetic-secret-456"


class FakeHermes:
    def __init__(self, tmp_path, existing=(), fail=None):
        self.home, self.calls, self.existing, self.fail, self.installed = tmp_path / "hermes", [], set(existing), fail, set()

    def __call__(self, argv, **kwargs):
        self.calls.append(list(argv))
        words = argv[1:]
        if self.fail and words[:len(self.fail)] == self.fail:
            return subprocess.CompletedProcess(argv, 1, "", "boom\nlast line")
        if words[:2] == ["profile", "show"]:
            return subprocess.CompletedProcess(argv, 0 if words[2] in self.existing else 1, "",
                                               "" if words[2] in self.existing else f"Error: Profile '{words[2]}' does not exist.\n")
        if words[2:4] == ["plugins", "list"]:
            return subprocess.CompletedProcess(argv, 0, "superpowers │ enabled\n" if words[1] in self.installed else "none\n", "")
        if words[2:4] == ["plugins", "install"]:
            self.installed.add(words[1])
        if words[:2] == ["profile", "create"]:
            self.existing.add(words[2])
        if words[2:4] == ["config", "env-path"]:
            folder = self.home / words[1]
            folder.mkdir(parents=True, exist_ok=True)
            return subprocess.CompletedProcess(argv, 0, str(folder / ".env") + "\n", "")
        return subprocess.CompletedProcess(argv, 0, "", "")

    def env(self, name):
        return (self.home / name / ".env")


def loaded_of(tmp_path, key=True):
    (tmp_path / "key").write_text(KEY + "\n")
    (tmp_path / "engine.toml").write_text('[providers.laptop]\nkind = "local"\nruntime = "system"\nmodels = ["q"]\nmodel_path = "/m/q.gguf"\nwindow = 4096\n'
                                          + (f'key_file = "{tmp_path / "key"}"\n' if key else ""))
    return settings.load(None, tmp_path / "machine.toml", shipped=shipped.DIR)


def test_ensure_profile_creates_missing(tmp_path):
    fake = FakeHermes(tmp_path)
    hermes_agent.ensure_profile(loaded_of(tmp_path, key=False), "laptop", "laptop", run=fake, url=URL)
    assert fake.calls[:2] == [["hermes", "profile", "show", "laptop"], ["hermes", "profile", "create", "laptop"]]


def test_ensure_profile_skips_existing(tmp_path):
    fake = FakeHermes(tmp_path, existing={"laptop"})
    hermes_agent.ensure_profile(loaded_of(tmp_path, key=False), "laptop", "laptop", run=fake, url=URL)
    assert fake.calls[0] == ["hermes", "profile", "show", "laptop"] and ["hermes", "profile", "create", "laptop"] not in fake.calls


def test_failed_install_is_retried_on_the_next_start(tmp_path):
    from vataga.engine.agent import AgentError
    loaded = loaded_of(tmp_path, key=False)
    broken = FakeHermes(tmp_path, fail=["-p", "laptop", "plugins", "install"])
    with pytest.raises(AgentError):
        hermes_agent.ensure_profile(loaded, "laptop", "laptop", run=broken, url=URL)
    fake = FakeHermes(tmp_path, existing=broken.existing)
    hermes_agent.ensure_profile(loaded, "laptop", "laptop", run=fake, url=URL)
    assert ["hermes", "-p", "laptop", "plugins", "install", "obra/superpowers"] in fake.calls


def test_missing_hermes_binary_is_agent_error(tmp_path):
    from vataga.engine.agent import AgentError
    def gone(argv, **kwargs):
        raise FileNotFoundError("hermes")
    with pytest.raises(AgentError, match="cannot run hermes"):
        hermes_agent.ensure_profile(loaded_of(tmp_path, key=False), "laptop", "laptop", run=gone, url=URL)


@pytest.mark.parametrize("failing", [["profile", "create"], ["-p", "laptop", "plugins"], ["-p", "laptop", "config", "set"]])
def test_ensure_profile_failure_is_agent_error(tmp_path, failing):
    from vataga.engine.agent import AgentError
    fake = FakeHermes(tmp_path, fail=failing)
    with pytest.raises(AgentError, match="last line"):
        hermes_agent.ensure_profile(loaded_of(tmp_path), "laptop", "laptop", run=fake, url=URL)



def test_profile_failure_with_whitespace_output_is_agent_error(tmp_path):
    from vataga.engine.agent import AgentError
    fake = FakeHermes(tmp_path)
    def failing(argv, **kwargs):
        if argv[1:3] == ["profile", "create"]:
            return subprocess.CompletedProcess(argv, 1, " ", " \n")
        return fake(argv, **kwargs)
    with pytest.raises(AgentError, match="hermes profile failed"):
        hermes_agent.ensure_profile(loaded_of(tmp_path, key=False), "laptop", "laptop", run=failing, url=URL)

def test_profile_installs_superpowers(tmp_path):
    fake = FakeHermes(tmp_path)
    hermes_agent.ensure_profile(loaded_of(tmp_path, key=False), "laptop", "laptop", run=fake, url=URL)
    assert ["hermes", "-p", "laptop", "plugins", "install", "obra/superpowers"] in fake.calls
    assert fake.calls.index(["hermes", "profile", "create", "laptop"]) < fake.calls.index(["hermes", "-p", "laptop", "plugins", "install", "obra/superpowers"])


def test_keyed_profile_key_env(tmp_path):
    fake = FakeHermes(tmp_path, existing={"laptop"})
    hermes_agent.ensure_profile(loaded_of(tmp_path), "laptop", "laptop", run=fake, url=URL)
    sets = [call for call in fake.calls if call[3:5] == ["config", "set"]]
    assert [call[5:] for call in sets] == [["model.provider", "custom"], ["model.base_url", URL], ["model.key_env", "VATAGA_MODEL_KEY"]]
    assert fake.env("laptop").read_text() == f"VATAGA_MODEL_KEY={KEY}\n"
    assert fake.env("laptop").stat().st_mode & 0o777 == 0o600
    assert not any(KEY in word for call in fake.calls for word in call)


def test_profile_rewritten_on_url_change(tmp_path):
    fake = FakeHermes(tmp_path, existing={"laptop"})
    loaded = loaded_of(tmp_path)
    count = lambda: len([call for call in fake.calls if call[3:5] == ["config", "set"]])
    hermes_agent.ensure_profile(loaded, "laptop", "laptop", run=fake, url=URL)
    hermes_agent.ensure_profile(loaded, "laptop", "laptop", run=fake, url=URL)
    assert count() == 3                     # the same url and key: nothing is rewritten
    hermes_agent.ensure_profile(loaded, "laptop", "laptop", run=fake, url="http://127.0.0.1:9/v1")
    assert count() == 6
    (tmp_path / "key").write_text("synthetic-other-789\n")
    hermes_agent.ensure_profile(loaded, "laptop", "laptop", run=fake, url="http://127.0.0.1:9/v1")
    assert count() == 9 and fake.env("laptop").read_text() == "VATAGA_MODEL_KEY=synthetic-other-789\n"


def test_keyed_profile_keeps_other_env_lines(tmp_path):
    fake = FakeHermes(tmp_path, existing={"laptop"})
    fake.env("laptop").parent.mkdir(parents=True)
    fake.env("laptop").write_text("OTHER=1\nVATAGA_MODEL_KEY=old\n")
    hermes_agent.ensure_profile(loaded_of(tmp_path), "laptop", "laptop", run=fake, url=URL)
    assert fake.env("laptop").read_text() == f"OTHER=1\nVATAGA_MODEL_KEY={KEY}\n"


def test_existing_env_is_private_before_write(tmp_path, monkeypatch):
    fake = FakeHermes(tmp_path, existing={"laptop"})
    env = fake.env("laptop")
    env.parent.mkdir(parents=True)
    env.write_text("OTHER=1\n")
    env.chmod(0o644)
    original = hermes_agent.os.fdopen

    def checked(descriptor, *args, **kwargs):
        assert hermes_agent.os.fstat(descriptor).st_mode & 0o777 == 0o600
        return original(descriptor, *args, **kwargs)

    monkeypatch.setattr(hermes_agent.os, "fdopen", checked)
    hermes_agent.ensure_profile(loaded_of(tmp_path), "laptop", "laptop", run=fake, url=URL)


def test_profile_filesystem_failure_is_agent_error(tmp_path, monkeypatch):
    fake = FakeHermes(tmp_path, existing={"laptop"})
    loaded = loaded_of(tmp_path)
    def fail(*args, **kwargs):
        raise OSError(KEY)
    monkeypatch.setattr(hermes_agent, "write_private", fail)
    with pytest.raises(hermes_agent.AgentError) as error:
        hermes_agent.ensure_profile(loaded, "laptop", "laptop", run=fake, url=URL)
    assert KEY not in str(error.value)


def test_concurrent_profile_setup_is_serialized(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    monkeypatch.setenv("HOME", str(tmp_path))
    loaded = loaded_of(tmp_path)
    fake = FakeHermes(tmp_path)
    first_show = Event()
    second_show = Event()
    shows = []

    def concurrent_hermes(argv, **kwargs):
        if argv[1:3] == ["profile", "show"]:
            missing = argv[3] not in fake.existing
            shows.append(missing)
            if len(shows) == 1:
                first_show.set()
                second_show.wait(0.3)
            else:
                second_show.set()
            return subprocess.CompletedProcess(argv, int(missing), "", f"Error: Profile '{argv[3]}' does not exist.\n" if missing else "")
        return fake(argv, **kwargs)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(hermes_agent.ensure_profile, loaded, "laptop", "laptop", concurrent_hermes, URL)
        assert first_show.wait(2)
        second = pool.submit(hermes_agent.ensure_profile, loaded, "laptop", "laptop", concurrent_hermes, URL)
        first.result()
        second.result()
    assert shows == [True, False]
    assert fake.calls.count(["hermes", "profile", "create", "laptop"]) == 1
    assert len([call for call in fake.calls if call[3:5] == ["config", "set"]]) == 3


def test_interrupted_rewrite_repairs_restored_profile(tmp_path, monkeypatch):
    fake = FakeHermes(tmp_path, existing={"laptop"})
    loaded = loaded_of(tmp_path)
    hermes_agent.ensure_profile(loaded, "laptop", "laptop", run=fake, url=URL)
    original = hermes_agent.write_private

    def interrupted(path, text):
        if path.name == hermes_agent.MARKER:
            raise OSError("interrupted")
        original(path, text)

    (tmp_path / "key").write_text("synthetic-other-789\n")
    with monkeypatch.context() as patch:
        patch.setattr(hermes_agent, "write_private", interrupted)
        with pytest.raises(hermes_agent.AgentError):
            hermes_agent.ensure_profile(loaded, "laptop", "laptop", run=fake, url="http://127.0.0.1:9/v1")
    (tmp_path / "key").write_text(KEY + "\n")
    fake.calls.clear()
    hermes_agent.ensure_profile(loaded, "laptop", "laptop", run=fake, url=URL)
    assert [call[5:] for call in fake.calls if call[3:5] == ["config", "set"]] == [
        ["model.provider", "custom"], ["model.base_url", URL], ["model.key_env", "VATAGA_MODEL_KEY"]]
    assert fake.env("laptop").read_text() == f"VATAGA_MODEL_KEY={KEY}\n"


def test_profile_command_timeout_is_agent_error(tmp_path):
    def hung(argv, **kwargs):
        assert kwargs.get('timeout') == 2
        raise subprocess.TimeoutExpired(argv, 2)
    loaded = loaded_of(tmp_path, key=False)
    original = loaded.value
    loaded.value = lambda key, *args: 2 if key == 'agents.hermes.profile_timeout' else original(key, *args)
    with pytest.raises(hermes_agent.AgentError, match='timed out'):
        hermes_agent.ensure_profile(loaded, 'laptop', 'laptop', run=hung, url=URL)


def test_profile_lock_timeout_is_agent_error(tmp_path, monkeypatch):
    import fcntl
    import hashlib
    monkeypatch.setattr(hermes_agent.Path, 'home', lambda: tmp_path)
    loaded = loaded_of(tmp_path, key=False)
    original = loaded.value
    loaded.value = lambda key, *args: 1 if key == 'agents.hermes.profile_timeout' else original(key, *args)
    lock_dir = tmp_path / '.hermes' / '.vataga-locks'
    lock_dir.mkdir(parents=True)
    with (lock_dir / hashlib.sha256(b'laptop').hexdigest()).open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with pytest.raises(hermes_agent.AgentError, match='lock timed out'):
            hermes_agent.ensure_profile(loaded, 'laptop', 'laptop', run=FakeHermes(tmp_path), url=URL)


def test_profile_show_failure_does_not_create_profile(tmp_path):
    fake = FakeHermes(tmp_path, fail=["profile", "show"])
    with pytest.raises(hermes_agent.AgentError, match="last line"):
        hermes_agent.ensure_profile(loaded_of(tmp_path, key=False), "laptop", "laptop", run=fake, url=URL)
    assert fake.calls == [["hermes", "profile", "show", "laptop"]]


def test_provider_without_key_file_clears_a_previous_key(tmp_path):
    fake = FakeHermes(tmp_path, existing={"laptop"})
    keyed = loaded_of(tmp_path)
    hermes_agent.ensure_profile(keyed, "laptop", "laptop", run=fake, url=URL)
    fake.env("laptop").write_text(f"OTHER=1\nVATAGA_MODEL_KEY={KEY}\n")
    before = len(fake.calls)
    unkeyed = loaded_of(tmp_path, key=False)
    hermes_agent.ensure_profile(unkeyed, "laptop", "laptop", run=fake, url="http://127.0.0.1:9/v1")
    sets = [call[5:] for call in fake.calls[before:] if call[3:5] == ["config", "set"]]
    assert sets == [["model.provider", "custom"], ["model.base_url", "http://127.0.0.1:9/v1"], ["model.key_env", ""]]
    assert fake.env("laptop").read_text() == "OTHER=1\n" and KEY not in (fake.env("laptop").parent / hermes_agent.MARKER).read_text()
    again = len(fake.calls)
    hermes_agent.ensure_profile(unkeyed, "laptop", "laptop", run=fake, url="http://127.0.0.1:9/v1")
    assert not [call for call in fake.calls[again:] if call[3:5] == ["config", "set"]]


def test_never_keyed_profile_is_not_touched(tmp_path):
    fake = FakeHermes(tmp_path, existing={"laptop"})
    hermes_agent.ensure_profile(loaded_of(tmp_path, key=False), "laptop", "laptop", run=fake, url=URL)
    assert not [call for call in fake.calls if call[3:5] == ["config", "set"]]
