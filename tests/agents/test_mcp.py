"""The MCP servers of a run (`RunSpec.mcp_servers`) through each client's own API, against the recordings of the real clients
(`mcp_recorded.txt`) and the stdio server fixture `fixtures/mcp_echo.py`."""
import dataclasses
import hashlib
import json
import sys
from pathlib import Path

from vataga.agents import claude, codex, hermes, protocol
from tests.agents import test_claude, test_codex
from tests.agents.test_hermes import short  # noqa: F401  (fixture)

HERE = Path(__file__).parent
ECHO = str(HERE / "fixtures" / "mcp_echo.py")
SERVERS = {"vataga_browser": protocol.McpServer(sys.executable, (ECHO, "--log", "/run/echo.log"))}
WIRE = {"command": sys.executable, "args": [ECHO, "--log", "/run/echo.log"]}


def tree(*folders):
    """`{path: sha256}` of every file under `folders`."""
    return {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for folder in folders for p in sorted(Path(folder).rglob("*")) if p.is_file()}


# --- Claude ---------------------------------------------------------------------------------------------------------------


def test_claude_mcp_config(tmp_path, monkeypatch):
    run = test_claude.Run(tmp_path, monkeypatch, test_claude.recording("mcp"), tools=("browser",), mcp_servers=SERVERS)
    run.go()
    argv = json.loads(run.log.read_text().splitlines()[0])["argv"]
    assert json.loads(argv[argv.index("--mcp-config") + 1]) == {"mcpServers": {"vataga_browser": WIRE}}
    assert claude.CAPABILITIES["mcp"] is True


def test_claude_without_servers_has_no_mcp_config(tmp_path, monkeypatch):
    run = test_claude.Run(tmp_path, monkeypatch, test_claude.recording("mcp"))
    run.go()
    assert "--mcp-config" not in json.loads(run.log.read_text().splitlines()[0])["argv"]


# --- Codex ----------------------------------------------------------------------------------------------------------------


def test_codex_config_mcp_servers(tmp_path, monkeypatch):
    run = test_codex.Run(tmp_path, monkeypatch, "mcp", tools=("browser",), mcp_servers=SERVERS)
    assert run.outcome["verdict"] == "done", run.outcome
    assert run.sent("thread/start")[0]["params"]["config"]["mcp_servers"] == {"vataga_browser": WIRE}
    assert codex.CAPABILITIES["mcp"] is True


def test_codex_resume_carries_the_servers(tmp_path, monkeypatch):
    def resume(entries):
        return [[who, {**m, "method": "thread/resume"} if m.get("method") == "thread/start" else m] for who, m in entries]
    run = test_codex.Run(tmp_path, monkeypatch, "mcp", edit=resume, resume="thread-1", tools=("browser",), mcp_servers=SERVERS)
    assert run.sent("thread/resume")[0]["params"]["config"]["mcp_servers"] == {"vataga_browser": WIRE}


def test_codex_without_servers_has_no_mcp_servers(tmp_path, monkeypatch):
    run = test_codex.Run(tmp_path, monkeypatch, "final")
    assert "mcp_servers" not in run.sent("thread/start")[0]["params"]["config"]


# --- no client file is touched ----------------------------------------------------------------------------------------------

def test_no_profile_file_changed(tmp_path, short, monkeypatch):  # noqa: F811
    claude_home, codex_home, hermes_home = tmp_path / "claude", tmp_path / "codex", tmp_path / "hermes"
    for folder in (claude_home, codex_home, hermes_home):
        (folder / "sub").mkdir(parents=True)
        (folder / "config.toml").write_text("keep = 1\n")
        (folder / "sub" / "state.json").write_text("{}")
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    monkeypatch.setenv("HERMES_HOME", str(hermes_home))
    before = tree(claude_home, codex_home, hermes_home)
    (tmp_path / "c").mkdir()
    claude_run = test_claude.Run(tmp_path / "c", monkeypatch, test_claude.recording("mcp"), tools=("browser",), mcp_servers=SERVERS)
    claude_run.spec = dataclasses.replace(claude_run.spec, client={**claude_run.spec.client, "config_dir": str(claude_home)})
    claude_run.go()
    test_codex.Run(tmp_path, monkeypatch, "mcp", tools=("browser",), mcp_servers=SERVERS)
    assert tree(claude_home, codex_home, hermes_home) == before
