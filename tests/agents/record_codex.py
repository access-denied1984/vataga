"""Records tests/agents/data/codex_<case>.jsonl: the adapter against the real `codex app-server`, with a fake model server.

    python -m tests.agents.record_codex [case ...]

The recording holds every JSON-RPC message of one run (`["client"|"server", message]`), with the temporary folders rewritten to
`/work` and `/codex-home`. `tests/agents/data/codex_version.txt` holds `codex --version`, the command line is in `COMMAND`.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from vataga.agents import codex, hooks, protocol
from tests.agents.fake_responses import FakeResponses
from tests.agents.specs import spec

HERE = Path(__file__).parent
DATA = HERE / "data"
FIX = HERE / "fixtures"
COMMAND = "python -m tests.agents.record_codex  # adapter -> tests/agents/tee_app_server.py -> codex app-server, CODEX_HOME temporary"
GOOD = json.dumps({"verdict": "done", "data": {"summary": "all done"}})
ls = {"call": {"name": "exec_command", "arguments": {"cmd": "ls"}}}
PATCH = "*** Begin Patch\n*** Add File: note.txt\n+hello\n*** End Patch\n"

CASES = {
    "final": dict(steps=[{"text": GOOD}]),
    "chat": dict(steps=[{"text": "just a reply"}], kind="chat"),
    "allow": dict(steps=[ls, {"text": GOOD}], hook="log"),
    "decline": dict(steps=[ls, {"text": GOOD}], hook="deny_exit_2"),
    "filechange": dict(steps=[{"call": {"name": "exec_command", "arguments": {"cmd": f"apply_patch <<'EOF'\n{PATCH}EOF"}}}, {"text": GOOD}],
                       hook="deny_exit_2", matcher="edit"),
    "retry": dict(steps=[{"text": "no json here"}, {"text": GOOD}]),
    "retry_failed": dict(steps=[{"text": "no json here"}, {"text": '{"verdict": "nope", "data": {}}'}]),
    "user_input": dict(steps=[{"call": {"name": "request_user_input", "arguments": {"questions": [
        {"id": "q1", "header": "Choice", "question": "Which one?", "options": [{"label": "A", "description": "the first"}]}]}}},
        {"text": GOOD}], config='[features]\ndefault_mode_request_user_input = true\n'),
    "mcp": dict(steps=[{"text": GOOD}], mcp=True),
    "interrupt": dict(steps=[{"wait": 30, "text": "late"}], interrupt=True),
}


def build(case: str, work: str, url: str, key: Path, resume=None):
    plan = CASES[case]
    hook = plan.get("hook")
    entries = (protocol.HookEntry("h", "before_tool", plan.get("matcher", "shell"), hook, 10),) if hook else ()
    return spec(folder=work, tmpdir=work, hooks=entries, resume=resume, kind=plan.get("kind", "role"), tools=("browser",) if plan.get("mcp") else (),
                mcp_servers={"vataga_browser": protocol.McpServer(sys.executable, (str(FIX / "mcp_echo.py"),))} if plan.get("mcp") else {},
                endpoint=protocol.Endpoint(url, str(key)), tool_env={"HOOK_LOG": str(Path(work) / "hook.log")}, model="m",
                client={"binary": str(HERE / "tee_app_server.py"), "write_mode": "workspace-write"}, title="Recorded")


def scrub(text: str) -> str:
    """What names this machine, the user or the installation goes out of a recording."""
    import re
    text = text.replace(os.getcwd(), "/repo").replace(str(Path.home()), "/home/user")
    text = re.sub(r'"installationId": "[^"]*"', '"installationId": "installation"', text)
    return re.sub(r'"serverName": "[^"]*"', '"serverName": "server"', text)


def record(case: str, home: Path, resume: str | None = None) -> list[str]:
    plan = CASES[case]
    work = tempfile.mkdtemp(prefix="work")
    run_home = Path(tempfile.mkdtemp(prefix="run"))
    key = run_home / "key"
    key.write_text("synthetic-key")
    log = run_home / "tee.jsonl"
    os.environ.update(TEE_LOG=str(log), CODEX_HOME=str(home))
    hooks._argv = lambda words: [sys.executable, str(FIX / f"hook_{words[0]}.py")]
    with FakeResponses(list(plan["steps"])) as server:
        (home / "config.toml").write_text('suppress_unstable_features_warning = true\n' + plan.get("config", ""))
        if plan.get("interrupt"):
            def later():
                while not (log.exists() and "turn/started" in log.read_text()):
                    time.sleep(0.1)
                time.sleep(0.5)
                codex.interrupt()
            threading.Thread(target=later, daemon=True).start()
        run_spec = build(case, work, server.url, key, resume)
        outcome = codex.run(run_home, run_spec, {"hidden": [], "secret_env": {}})
    print(case, outcome["verdict"], outcome["data"])
    text = log.read_text().replace(work, "/work").replace(str(home), "/codex-home").replace(str(run_home), "/run")
    text = scrub(text)
    return text.splitlines(), outcome


def record_call(case: str, function) -> list[str]:
    """`describe` and `limits` against the real server: one connection, no run."""
    home = Path(tempfile.mkdtemp(prefix="codexhome"))
    log = home / "tee.jsonl"
    os.environ.update(TEE_LOG=str(log), CODEX_HOME=str(home))
    (home / "config.toml").write_text("suppress_unstable_features_warning = true\n")
    try:
        print(case, function({"binary": str(HERE / "tee_app_server.py")}))
    except Exception as error:
        print(case, "failed:", error)
    return scrub(log.read_text().replace(str(home), "/codex-home")).splitlines()


def record_status(home: Path) -> list[str]:
    """The thread's MCP status (`mcpServerStatus/list`) for a thread started with the run's `config.mcp_servers`: the server is `connected`
    and lists its `echo` tool. Not replayed against the adapter, which never asks."""
    work = tempfile.mkdtemp(prefix="work")
    log = Path(tempfile.mkdtemp(prefix="run")) / "tee.jsonl"
    (log.parent / "key").write_text("synthetic-key")
    os.environ.update(TEE_LOG=str(log), CODEX_HOME=str(home))
    (home / "config.toml").write_text("suppress_unstable_features_warning = true\n")
    with FakeResponses([{"text": GOOD}]) as server:
        run_spec = build("mcp", work, server.url, log.parent / "key")
        run = codex.Run(log.parent, run_spec, {})
        connection = codex.Server(run_spec.client, cwd=work, env=run.server_env())
        connection.start()
        try:
            started = connection.call("thread/start", run.thread_params())
            print("mcp status", connection.call("mcpServerStatus/list", {"threadId": started["thread"]["id"]}))
        finally:
            connection.close()
    return scrub(log.read_text().replace(work, "/work").replace(str(home), "/codex-home")).splitlines()


def main(names: list[str]) -> None:
    DATA.mkdir(exist_ok=True)
    version = subprocess.run(["codex", "--version"], capture_output=True, text=True).stdout.strip()
    (DATA / "codex_version.txt").write_text(f"{version}\n{COMMAND}\n")
    for case, function in (("describe", codex.describe), ("limits", codex.limits)):
        if not names or case in names:
            (DATA / f"codex_{case}.jsonl").write_text("\n".join(record_call(case, function)) + "\n")
    if not names or "mcp_status" in names:
        (DATA / "codex_mcp_status.jsonl").write_text("\n".join(record_status(Path(tempfile.mkdtemp(prefix="codexhome")))) + "\n")
    for case in [c for c in names or CASES if c != "mcp_status"]:
        if case in ("describe", "limits"):
            continue
        home = Path(tempfile.mkdtemp(prefix="codexhome"))
        lines, outcome = record(case, home)
        (DATA / f"codex_{case}.jsonl").write_text("\n".join(lines) + "\n")
        if case == "allow":      # a second run resumes the first one's thread
            lines, _ = record("decline", home, resume=outcome["session"])
            (DATA / "codex_resume.jsonl").write_text("\n".join(lines) + "\n")
        shutil.rmtree(home, ignore_errors=True)


if __name__ == "__main__":
    main(sys.argv[1:])
