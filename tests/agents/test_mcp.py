"""The MCP servers of a run (`RunSpec.mcp_servers`) through each client's own API, against the recordings of the real clients
(`mcp_recorded.txt`) and the stdio server fixture `fixtures/mcp_echo.py`."""
import dataclasses
import hashlib
import json
import subprocess
import sys
from pathlib import Path

from vataga.agents import claude, codex, hermes, protocol
from tests.agents import test_claude, test_codex, test_hermes
from tests.agents.test_hermes import short  # noqa: F401  (fixture)

HERE = Path(__file__).parent
ECHO = str(HERE / "fixtures" / "mcp_echo.py")
SERVERS = {"vataga_browser": protocol.McpServer(sys.executable, (ECHO, "--log", "/run/echo.log"))}
WIRE = {"command": sys.executable, "args": [ECHO, "--log", "/run/echo.log"]}


def tree(*folders):
    """`{path: sha256}` of every file under `folders`."""
    return {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for folder in folders for p in sorted(Path(folder).rglob("*")) if p.is_file()}


def test_the_fixture_server_lists_and_calls_its_tool(tmp_path):
    lines = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
             {"jsonrpc": "2.0", "method": "notifications/initialized"},
             {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
             {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "echo", "arguments": {"text": "hi"}}}]
    done = subprocess.run([sys.executable, ECHO, "--log", str(tmp_path / "log")], input="".join(json.dumps(m) + "\n" for m in lines),
                          capture_output=True, text=True, timeout=30)
    answers = [json.loads(line) for line in done.stdout.splitlines()]
    assert [a["id"] for a in answers] == [1, 2, 3]
    assert answers[1]["result"]["tools"][0]["name"] == "echo" and answers[2]["result"]["content"][0]["text"] == "hi"
    assert "method tools/list" in (tmp_path / "log").read_text()


# --- Claude ---------------------------------------------------------------------------------------------------------------

def test_recorded_claude_lists_the_server():
    init = next(l["msg"] for l in test_claude.recording("mcp") if l["msg"].get("subtype") == "init")
    assert init["mcp_servers"] == [{"name": "vataga_browser", "status": "connected", "source": "dynamic"}]
    assert "mcp__vataga_browser__echo" in init["tools"]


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

def test_recorded_codex_status_lists_the_server():
    status = next(m for who, m in test_codex.recording("mcp_status") if who == "server" and "data" in (m.get("result") or {}))["result"]["data"]
    assert [(s["name"], s["runtimeStatus"], sorted(s["tools"])) for s in status] == [("vataga_browser", "connected", ["echo"])]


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


# --- Hermes ---------------------------------------------------------------------------------------------------------------

def test_hermes_editor_mcp(short, monkeypatch):  # noqa: F811
    """The gateway refuses `session.mutate editor_mcp` on a session of `source: tool` (hermes_editor_mcp.jsonl): the run fails with the
    gateway's reason and nothing is submitted, so the model is never started without the tools it was promised."""
    run = test_hermes.Run(short, monkeypatch, "editor_mcp", tools=("browser",), mcp_servers=SERVERS)
    [mutation] = run.sent("session.mutate")
    assert mutation["operation"] == "editor_mcp"
    assert mutation["payload"] == {"mcp_servers": [{"name": "vataga_browser", "command": sys.executable, "args": [ECHO, "--log", "/run/echo.log"], "env": []}]}
    assert (mutation["expected_revision"], mutation["expected_generation"]) == (0, 0)
    assert run.sent("prompt.submit") == []                     # before the first prompt, and none after the refusal
    assert run.outcome["verdict"] == "failed" and "refused the MCP servers" in run.outcome["data"]["errors"][0]
    assert hermes.CAPABILITIES["mcp"] is False                 # so `AdapterAgent.start` never hands Hermes a tool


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
    test_hermes.Run(short, monkeypatch, "editor_mcp", tools=("browser",), mcp_servers=SERVERS)
    assert tree(claude_home, codex_home, hermes_home) == before
