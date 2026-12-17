"""The tools port (`vataga/engine/tools.py`): a tool's MCP server per run, its argv words and the browser's secrets file."""
import json
import time
from types import SimpleNamespace

import pytest

from vataga import cli
from vataga import shipped
from vataga.engine import adapter_agent, agent, agents, processes, providers, settings, tools
from tests.engine.test_settings import Home, home  # noqa: F401  (fixture)

SECRET = "pw-9f3"


def machine(check="true", server='["srv", "--cfg", "{run_dir}/c.json"]', extra=""):
    return (f'[agents.codex.tools.browser]\nserver = {server}\ncheck = "{check}"\ninstall = "install the browser"\n' + extra)


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def test_needed_unions_role_and_surfaces(home):
    home.machine_layer('[roles.qa]\ntools = ["browser"]\n[repositories."owner/app".live_check.surfaces.web]\ntools = ["browser"]\n'
                       '[repositories."owner/app".live_check.surfaces.api]\ntools = []\n')
    loaded = home.load()
    assert tools.needed(loaded, "qa", ["web", "api"], "owner/app") == ["browser"]
    assert tools.needed(loaded, "worker", ["api"], "owner/app") == []
    assert tools.needed(loaded, "worker", ["web"], "owner/app") == ["browser"]
    assert tools.needed(loaded, "worker", [], "owner/app") == []


def make_world(tmp_path, monkeypatch, extra="", mcp=True):
    """An `AdapterAgent` for `claude` over the fake adapter program, which reports the servers and the secrets file it was given."""
    from tests.engine.test_adapter_agent import FAKE
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("FAKE_MCP", "1" if mcp else "")
    (tmp_path / "work").mkdir(exist_ok=True)
    body = f'[agents]\nstop_grace = 5\n[agents.claude]\nprogram = ["{{python}}", {json.dumps(str(FAKE))}]\n' + extra
    loaded = settings.load(None, tmp_path / "machine.toml", body, shipped=shipped.DIR)
    return loaded, adapter_agent.AdapterAgent(loaded, "claude", tmp_path / "agents")


def run_spec(loaded, tmp_path, tools=("browser",), prompt="mcp"):
    return agents.spec_of(loaded, None, "qa", "anthropic:m", str(tmp_path / "work"), prompt, "high", tools)


SERVER = 'server = ["srv", "--cfg", "{run_dir}/c.json", \'{"a":1}\', "{folder}", "{secrets_file}"]'


def finish(adapter, handle):
    for _ in range(400):
        if adapter.poll(handle) == "finished":
            return
        time.sleep(0.05)
    raise AssertionError("agent did not finish")


def test_no_tool_no_server(tmp_path, monkeypatch):
    loaded, adapter = make_world(tmp_path, monkeypatch, f"[agents.claude.tools.browser]\n{SERVER}\ncheck = \"true\"\n")
    assert run_spec(loaded, tmp_path, tools=()).mcp_servers == {}
    handle = adapter.start(run_spec(loaded, tmp_path, tools=(), prompt="mcp"))
    finish(adapter, handle)
    assert json.loads((adapter.state / handle / "seen.json").read_text())["mcp_servers"] == {}
    assert not (adapter.state / handle / "browser.secrets").exists()
    assert list(run_spec(loaded, tmp_path).mcp_servers) == ["vataga_browser"]


def test_server_argv_expanded(tmp_path, monkeypatch):
    loaded, adapter = make_world(tmp_path, monkeypatch, f"[agents.claude.tools.browser]\n{SERVER}\ncheck = \"true\"\n")
    handle = adapter.start(run_spec(loaded, tmp_path))
    finish(adapter, handle)
    home = adapter.state / handle
    seen = json.loads((home / "seen.json").read_text())["mcp_servers"]
    assert seen == {"vataga_browser": {"command": "srv", "args": ["--cfg", f"{home}/c.json", '{"a":1}', str((tmp_path / "work").resolve()),
                                                                 str(home / "browser.secrets")]}}
    assert json.loads((home / "run.json").read_text())["mcp_servers"]["vataga_browser"]["command"] == "srv"


def test_args_key_refused(home):
    home.machine_layer('[agents.codex.tools.browser]\nargs = ["--x"]\ncheck = "true"\n')
    with pytest.raises(settings.SettingsError) as error:
        home.load()
    assert "agents.codex.tools.browser.args" in str(error.value) and "agents.codex.tools.browser.server" in str(error.value)
    home.machine_layer('[agents.codex.tools.browser]\nserver = ["srv"]\ncheck = "true"\n')
    assert tools.server(home.load(), "codex", "browser") == ["srv"] and tools.server(home.load(), "codex", "none") == []


def test_secrets_file_mode_and_scrub(tmp_path, monkeypatch):
    loaded, adapter = make_world(tmp_path, monkeypatch, f"[agents.claude.tools.browser]\n{SERVER}\ncheck = \"true\"\n")
    handle = adapter.start(run_spec(loaded, tmp_path), env={"LOGIN": "me", "PASSWORD": SECRET})
    finish(adapter, handle)
    home = adapter.state / handle
    seen = json.loads((home / "seen.json").read_text())
    assert seen["secrets_file"] == f"LOGIN=me\nPASSWORD={SECRET}\n" and seen["secrets_mode"] == "600"
    for name in ("run.json", "agent.json"):
        assert SECRET not in (home / name).read_text()
    deadline = time.time() + 30
    while not adapter.scrub(handle, ["me", SECRET]):
        assert time.time() < deadline
        time.sleep(0.05)
    assert not (home / "browser.secrets").exists()


def test_secrets_file_only_when_named(tmp_path, monkeypatch):
    loaded, adapter = make_world(tmp_path, monkeypatch, '[agents.claude.tools.browser]\nserver = ["srv", "--x"]\ncheck = "true"\n')
    handle = adapter.start(run_spec(loaded, tmp_path), env={"PASSWORD": SECRET})
    finish(adapter, handle)
    assert not (adapter.state / handle / "browser.secrets").exists()


def test_refused_without_mcp_capability(tmp_path, monkeypatch):
    loaded, adapter = make_world(tmp_path, monkeypatch, '[agents.claude.tools.browser]\nserver = ["srv"]\ncheck = "true"\n', mcp=False)
    with pytest.raises(agent.AgentError, match="tools not supported"):
        adapter.start(run_spec(loaded, tmp_path))
    assert not (adapter.state).exists() or not list(adapter.state.iterdir())


def test_command_path_refuses_tools(tmp_path):
    adapter = processes.ProcessAgent("sh -c {prompt}", lambda lines: None, state=tmp_path / "agents")
    (tmp_path / "work").mkdir()
    with pytest.raises(agent.AgentError, match="tools not supported"):
        adapter.start("qa", "p:m", str(tmp_path / "work"), "true", handle="h", tools=("browser",))
    assert not (tmp_path / "agents" / "h").exists()


def test_start_passes_tools_through_routed_agent(tmp_path, home):
    home.machine_layer(machine(server='["srv", "{folder}"]').replace("codex", "claude"))
    loaded = home.load()
    seen = {}

    class Fake:
        def start(self, spec, handle, env, isolate):
            seen["tools"], seen["servers"] = spec.tools, spec.mcp_servers
            return "h"
    routed = agents.RoutedAgent(loaded, tmp_path)
    routed.built["program:claude"] = Fake()
    routed.start(agents.spec_of(loaded, None, "qa", "openai:gpt", "/f", "go", "high", ("browser",)), "h", {"A": "1"})
    assert seen["tools"] == ("browser",) and list(seen["servers"]) == ["vataga_browser"]
    routed.start(agents.spec_of(loaded, None, "qa", "openai:gpt", "/f", "go", "high"))
    assert seen["tools"] == () and seen["servers"] == {}


def test_ready_runs_check_once_per_ttl(home, tmp_path):
    home.machine_layer(f'[tools]\ncheck_ttl = 100\n[agents.codex.tools.browser]\nserver = []\ncheck = "sh -c \'echo x >> {tmp_path}/calls\'"\ninstall = "i"\n')
    loaded, state = home.load(), tmp_path / "state"
    state.mkdir()
    assert tools.ready(loaded, "codex", "browser", 1000.0, state) is True
    assert tools.ready(loaded, "codex", "browser", 1050.0, state) is True
    assert len((tmp_path / "calls").read_text().split()) == 1
    assert json.loads((state / "tools.json").read_text())["codex/browser"] == {"ready": True, "at": 1000.0}
    assert tools.ready(loaded, "codex", "browser", 1200.0, state) is True
    assert len((tmp_path / "calls").read_text().split()) == 2


def test_ready_false_when_check_fails(home, tmp_path):
    home.machine_layer('[agents.codex.tools.browser]\nserver = []\ncheck = "false"\ninstall = "i"\n')
    assert tools.ready(home.load(), "codex", "browser", 1.0, tmp_path) is False
    assert tools.ready(home.load(), "codex", "other", 1.0, tmp_path) is False


def test_ready_false_on_timeout(home, tmp_path):
    home.machine_layer('[tools]\ncheck_timeout = 1\n[agents.codex.tools.browser]\nserver = []\ncheck = "sleep 5"\ninstall = "i"\n')
    start = time.time()
    assert tools.ready(home.load(), "codex", "browser", 1.0, tmp_path) is False
    assert time.time() - start < 4


def test_install(home):
    home.machine_layer(machine())
    assert tools.install(home.load(), "codex", "browser") == "install the browser"
    assert tools.install(home.load(), "codex", "none") == ""


def test_lacking_reason(home, tmp_path):
    home.machine_layer('[providers.openai]\nagent = "codex"\n' + machine(check="true").replace("codex", "claude") + '[agents.codex.tools.browser]\nserver = []\n')
    loaded = home.load()
    lacks = tools.lacking(loaded, ["browser"], 1.0, tmp_path)
    assert lacks("openai:gpt") == "no tool browser"          # codex: no entry
    assert lacks("anthropic:opus") is None                   # claude: ready
    assert tools.lacking(loaded, [], 1.0, tmp_path)("openai:gpt") is None


def test_pick_words(home, tmp_path):
    home.machine_layer('[providers.openai]\nagent = "codex"\n' + machine().replace("codex", "claude") + '[agents.codex.tools.browser]\nserver = []\n')
    loaded = home.load()

    def engine(choose):
        return SimpleNamespace(loaded=loaded, state=tmp_path, choose=choose, now=lambda: 5)
    seen = {}

    def ok(role, loaded_, now, lacks=None):
        seen["lacks"] = lacks
        return providers.Pick("anthropic:opus", (), ())
    assert tools.pick(engine(ok), "qa", ["browser"], 1.0) == "ok"
    assert seen["lacks"]("openai:gpt") == "no tool browser"
    missing = lambda role, loaded_, now, lacks=None: providers.Wait(None, ("openai:gpt: no tool browser", "x:y: banned"))
    assert tools.pick(engine(missing), "qa", ["browser"], 1.0) == "no tool"
    closed = lambda role, loaded_, now, lacks=None: providers.Wait(None, ("openai:gpt: no tool browser", "anthropic:opus: window closed"))
    assert tools.pick(engine(closed), "qa", ["browser"], 1.0) == "closed"


def test_providers_lacks(home):
    home.machine_layer("")
    loaded = home.load()
    role = loaded.names("roles")[0]
    verdicts = providers.status(role, loaded, 0, readers={}, lacks=lambda model: "no tool browser")
    assert verdicts and all(not v.open and v.reason == "no tool browser" for v in verdicts)


def test_cli_tools_check(home, capsys):
    home.machine_layer(machine().replace("codex", "claude")
                       + '[agents.codex.tools.browser]\nserver = []\ncheck = "false"\ninstall = "install it by hand"\n')
    code = cli.run(["--config", str(home.machine), "engine", "tools", "check"])
    out = capsys.readouterr().out.splitlines()
    assert "claude/browser: ready" in out
    assert "codex/browser: not ready: install it by hand" in out
    assert code == 1


def test_lacking_when_server_empty(home, tmp_path):
    home.machine_layer('[providers.hermes]\nagent = "hermes"\n[agents.hermes.tools.browser]\nserver = []\ncheck = "true"\n')
    assert tools.lacking(home.load(), ['browser'], 1.0, tmp_path)('hermes:gpt') == 'no tool browser'
