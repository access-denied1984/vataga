"""Records Claude Code's stream-json host protocol against the fake Messages API server into `tests/agents/data/claude_*.jsonl`.

    python -m tests.agents.record_claude [case ...]

Each file: a first line `{"meta": {"case", "version", "command", ...}}`, then one line per message, `{"dir": "to", "msg"}` for
what the host sent and `{"dir": "from", "msg"}` for what the client printed. Synthetic key, temporary `CLAUDE_CONFIG_DIR`, no
real model or account. The one case Claude does not print for an API key (`rate_limit`) is marked `hand_written` in its meta.
"""
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from tests.agents.fake_anthropic import FakeAnthropic, text, tool

DATA = Path(__file__).resolve().parent / "data"
MODEL = "claude-sonnet-4-5"
SCHEMA = {"type": "object", "required": ["verdict", "data"],
          "properties": {"verdict": {"enum": ["done", "split"]}, "data": {"type": "object"}}}
HOOKS = {"PreToolUse": [{"matcher": "", "hookCallbackIds": ["before"]}], "PostToolUse": [{"matcher": "", "hookCallbackIds": ["after"]}]}
ASK = {"questions": [{"question": "Which?", "header": "H", "multiSelect": False, "options": [{"label": "A", "description": "a"}, {"label": "B", "description": "b"}]}]}


def user(content="go"):
    return {"type": "user", "message": {"role": "user", "content": content}}


def init(request_id="init-1"):
    return {"type": "control_request", "request_id": request_id, "request": {"subtype": "initialize", "hooks": HOOKS}}


def allow_or_deny(decision, reason="denied by the test"):
    def answer(message):
        request = message.get("request") or {}
        if message.get("type") == "control_request" and request.get("subtype") == "hook_callback":
            out = {"hookEventName": "PreToolUse", "permissionDecision": decision}
            if decision == "deny":
                out["permissionDecisionReason"] = reason
            body = out if request["callback_id"] == "before" else {}
            return {"type": "control_response", "response": {"subtype": "success", "request_id": message["request_id"], "response": {"hookSpecificOutput": body} if body else {}}}
    return answer


def interrupt_at_first_assistant(message):
    if message.get("type") == "assistant":
        return {"type": "control_request", "request_id": "int-1", "request": {"subtype": "interrupt"}}


def base_argv(*more):
    return ["claude", "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose", "--model", MODEL,
            "--permission-mode", "bypassPermissions", *more]


# case -> (argv extras, script, messages to send first, answer function)
CASES = {
    "hook_deny": ([], [[tool("Bash", {"command": "echo hi"})], [text("the hook said no")]], [init(), user("run it")], allow_or_deny("deny", "nope")),
    "hook_allow": ([], [[tool("Bash", {"command": "echo hi"})], [text("ran it")]], [init(), user("run it")], allow_or_deny("allow")),
    "structured": (["--json-schema", json.dumps(SCHEMA)], [[tool("StructuredOutput", {"verdict": "done", "data": {"summary": "s"}})]], [user()], None),
    "structured_null": (["--json-schema", json.dumps(SCHEMA)], [[text("no tool")]], [user()], None),
    "interrupt": ([], [[text("slow")]], [user()], interrupt_at_first_assistant),
    "ask_refused": ([], [[tool("AskUserQuestion", ASK)], [text("ok")]], [init(), user()], allow_or_deny("deny", "nobody answers")),
    "ask_hook": (["--permission-prompt-tool", "stdio"], [[tool("AskUserQuestion", ASK)], [text("ok")]], [init(), user()], allow_or_deny("deny", "nobody answers")),
}


ECHO = str(Path(__file__).resolve().parent / "fixtures" / "mcp_echo.py")
MCP = json.dumps({"mcpServers": {"vataga_browser": {"command": sys.executable, "args": [ECHO]}}})
CASES["mcp"] = (["--mcp-config", MCP], [[text("ok")]], [user()], None)     # `system/init.mcp_servers` lists the server of this run only


def version() -> str:
    return subprocess.run(["claude", "--version"], capture_output=True, text=True).stdout.strip()


def save(case: str, argv: list[str], lines: list[dict], **meta) -> None:
    DATA.mkdir(exist_ok=True)
    head = {"meta": {"case": case, "version": version(), "command": " ".join(argv).replace(sys.executable, "python").replace(ECHO, "tests/agents/fixtures/mcp_echo.py"), **meta}}
    with (DATA / f"claude_{case}.jsonl").open("w") as out:
        for line in [head, *lines]:
            out.write(json.dumps(line) + "\n")


def trimmed(message: dict) -> dict:
    """The slash-command catalogue of the `initialize` answer is thousands of lines no adapter reads."""
    response = (message.get("response") or {}).get("response")
    if isinstance(response, dict) and "commands" in response:
        message = json.loads(json.dumps(message))
        message["response"]["response"]["commands"] = []
    return message


def record(case: str) -> None:
    extras, script, first, answer = CASES[case]
    argv = base_argv(*extras)
    work, config = tempfile.mkdtemp(), tempfile.mkdtemp()
    log: list[dict] = []
    with FakeAnthropic(script, delay=0.5 if case == "interrupt" else 0.0) as server:
        env = {**os.environ, "ANTHROPIC_BASE_URL": server.url, "ANTHROPIC_API_KEY": "synthetic", "CLAUDE_CONFIG_DIR": config}
        process = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, cwd=work, env=env)

        def send(message):
            log.append({"dir": "to", "msg": message})
            process.stdin.write(json.dumps(message) + "\n")
            process.stdin.flush()
        for message in first:
            send(message)
        deadline = time.time() + 60
        for line in process.stdout:
            message = json.loads(line)
            log.append({"dir": "from", "msg": trimmed(message)})
            if message.get("type") == "result" or time.time() > deadline:
                break
            reply = answer(message) if answer else None
            if reply:
                send(reply)
        process.kill()
    save(case, argv, log)


def record_describe() -> None:
    argv = ["claude", "-p", "/usage", "--output-format", "stream-json", "--verbose"]
    work, config = tempfile.mkdtemp(), tempfile.mkdtemp()
    with FakeAnthropic() as server:
        env = {**os.environ, "ANTHROPIC_BASE_URL": server.url, "ANTHROPIC_API_KEY": "synthetic", "CLAUDE_CONFIG_DIR": config}
        done = subprocess.run(argv, capture_output=True, text=True, cwd=work, env=env, stdin=subprocess.DEVNULL, timeout=60)
    messages = [{"dir": "from", "msg": json.loads(line)} for line in done.stdout.splitlines() if line.strip()]
    save("describe", argv, messages)


def write_rate_limit() -> None:
    """Claude prints `rate_limit_event` only for a subscription sign-in, which a recording must not use: the shape is the
    one the SDK documents (`rate_limit_info`), marked hand-written, not recorded."""
    event = {"type": "rate_limit_event", "rate_limit_info": {"status": "allowed", "resetsAt": 1900000000, "rateLimitType": "five_hour",
                                                            "utilization": 0.42, "isUsingOverage": False}, "uuid": "u-1", "session_id": "s-1"}
    save("rate_limit", ["claude"], [{"dir": "from", "msg": event}], hand_written=True, note="hand-written, not recorded")


if __name__ == "__main__":
    wanted = sys.argv[1:] or [*CASES, "describe", "rate_limit"]
    for name in wanted:
        if name == "describe":
            record_describe()
        elif name == "rate_limit":
            write_rate_limit()
        else:
            record(name)
        print("recorded", name)
