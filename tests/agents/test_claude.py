import io
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

import vataga
from vataga.agents import claude, cli, hooks, protocol
from tests.agents.specs import spec as base_spec

HERE = Path(__file__).parent
FIX = HERE / "fixtures"
ROOT = str(Path(vataga.__file__).resolve().parent.parent)


def recording(case: str) -> list[dict]:
    return [line for line in map(json.loads, (HERE / "data" / f"claude_{case}.jsonl").read_text().splitlines()) if "meta" not in line]


def write_script(path: Path, lines: list[dict]) -> Path:
    path.write_text("".join(json.dumps(line) + "\n" for line in lines))
    return path


def retried(first: str, second: str) -> list[dict]:
    """`first`'s run, then a second turn replayed from `second`'s answers (the host sends one more user message)."""
    again = recording(second)
    start = next(i for i, line in enumerate(again) if line["dir"] == "to" and line["msg"]["type"] == "user")
    keep = [line for line in again[start:] if not (line["dir"] == "from" and line["msg"].get("subtype") == "init")]
    return [*recording(first), *keep]


class Run:
    """One adapter run over the fake client: `Run(tmp_path, monkeypatch, lines).go(...)`."""

    def __init__(self, tmp_path, monkeypatch, lines, **more):
        self.home = tmp_path / "home"
        self.home.mkdir()
        self.log = tmp_path / "fake.log"
        self.script = write_script(tmp_path / "script.jsonl", lines)
        binary = tmp_path / "claude"
        binary.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{HERE / "fake_claude.py"}" "$@"\n')
        binary.chmod(0o755)
        client = {"binary": str(binary), "write_mode": "bypassPermissions", "read_mode": "acceptEdits", "config_dir": str(tmp_path / "cfg")}
        self.spec = base_spec(endpoint=None, folder=str(tmp_path), tmpdir=str(tmp_path), hooks=(),
                              client=client, resume=None, verdicts=("done", "split"), result_schema={"required": ["summary"]},
                              **{"result_retries": 0, "tools": (), "mcp_servers": {}, **more})
        monkeypatch.setattr(hooks, "_argv", lambda words: [sys.executable, str(FIX / f"hook_{words[0]}.py"), *words[1:]])
        monkeypatch.setenv("FAKE_CLAUDE_SCRIPT", str(self.script))
        monkeypatch.setenv("FAKE_CLAUDE_LOG", str(self.log))

    def go(self, payload=None, spec=None):
        spec = spec or self.spec
        protocol.write_run(self.home, spec)
        code = cli.main(claude, ["run", str(self.home)], stdin=io.StringIO(json.dumps(payload or {"hidden": [], "secret_env": {}})))
        protocol.hide([])
        return code

    @property
    def outcome(self):
        return protocol.read_outcome(self.home)

    @property
    def events(self):
        return protocol.read_events(self.home)

    def received(self):
        return [e["received"] for e in map(json.loads, self.log.read_text().splitlines()) if "received" in e]

    def argv(self):
        return json.loads(self.log.read_text().splitlines()[0])["argv"]


def hook(name, command, event="before_tool", matcher="shell"):
    return protocol.HookEntry(name, event, matcher, command, 10)


def responses(run):
    return [m["response"]["response"] for m in run.received() if m["type"] == "control_response"]


def test_session_event_from_init(tmp_path, monkeypatch):
    lines = recording("structured")
    run = Run(tmp_path, monkeypatch, lines)
    assert run.go() == 0
    session = next(l["msg"]["session_id"] for l in lines if l["msg"].get("subtype") == "init")
    assert run.events[0] == {"type": "session", "id": session}
    assert run.outcome["session"] == session and (run.home / "exit").read_text() == "0"


def test_message_events(tmp_path, monkeypatch):
    run = Run(tmp_path, monkeypatch, recording("hook_allow"))
    assert run.go() == 0
    assert [e["text"] for e in run.events if e["type"] == "message"] == ["ran it"]
    tool = next(e for e in run.events if e["type"] == "tool")
    assert (tool["name"], tool["kind"], tool["input"], tool["decision"]) == ("Bash", "shell", {"command": "echo hi"}, "allow")
    assert len(tool["output_sha"]) == 64


def test_hook_deny_reaches_model(tmp_path, monkeypatch):
    run = Run(tmp_path, monkeypatch, recording("hook_deny"))
    assert run.go(spec=run.spec.__class__(**{**run.spec.__dict__, "hooks": (hook("gate", "deny_exit_2"),)})) == 0
    init = next(m for m in run.received() if m["type"] == "control_request")
    assert init["request"]["subtype"] == "initialize" and "PreToolUse" in init["request"]["hooks"]
    assert responses(run)[0] == {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                                        "permissionDecisionReason": "no shell today"}}
    tool = next(e for e in run.events if e["type"] == "tool")
    assert tool["decision"] == "deny" and tool["output_sha"] is None


def test_gate_without_daemon(tmp_path, monkeypatch):
    for name in list(os.environ):
        if name.startswith("VATAGA_") and name != "VATAGA_RUN_HOME":
            monkeypatch.delenv(name)
    run = Run(tmp_path, monkeypatch, recording("hook_deny"))
    spec = run.spec.__class__(**{**run.spec.__dict__, "hooks": (hook("gate", "deny_json"),)})
    assert run.go(spec=spec) == 0
    assert responses(run)[0]["hookSpecificOutput"]["permissionDecisionReason"] == "blocked by json"


def test_hook_failure_refuses_the_call(tmp_path, monkeypatch):
    run = Run(tmp_path, monkeypatch, recording("hook_deny"))
    spec = run.spec.__class__(**{**run.spec.__dict__, "hooks": (hook("gate", "crash"),)})
    assert run.go(spec=spec) == 0
    out = responses(run)[0]["hookSpecificOutput"]
    assert out["permissionDecision"] == "deny" and out["permissionDecisionReason"].startswith("hook gate failed:")


def test_after_tool_rewrite(tmp_path, monkeypatch):
    run = Run(tmp_path, monkeypatch, recording("hook_allow"))
    spec = run.spec.__class__(**{**run.spec.__dict__, "hooks": (hook("scrub", "rewrite_output ZZ", event="after_tool"),)})
    assert run.go(spec=spec) == 0
    after = responses(run)[1]["hookSpecificOutput"]
    assert after["hookEventName"] == "PostToolUse" and after["updatedToolOutput"].endswith("+ZZ")
    assert "'stdout': 'hi'" in after["updatedToolOutput"]


def test_allowed_call_is_left_to_the_client(tmp_path, monkeypatch):
    run = Run(tmp_path, monkeypatch, recording("hook_allow"))
    assert run.go() == 0
    assert responses(run)[0] == {}


def test_ask_user_question_denied_with_reply(tmp_path, monkeypatch):
    run = Run(tmp_path, monkeypatch, recording("ask_hook"))
    assert run.go() == 0
    assert responses(run)[0]["hookSpecificOutput"]["permissionDecisionReason"] == "no"
    questions = [e for e in run.events if e["type"] == "question"]
    assert questions == [{"type": "question", "text": "Which?", "options": ["A", "B"], "reply": "no"}]


def test_ask_user_question_refused_by_the_client_is_still_a_question(tmp_path, monkeypatch):
    run = Run(tmp_path, monkeypatch, recording("ask_refused"))
    assert run.go() == 0
    assert [e["text"] for e in run.events if e["type"] == "question"] == ["Which?"]


def test_structured_output_is_outcome(tmp_path, monkeypatch):
    run = Run(tmp_path, monkeypatch, recording("structured"))
    assert run.go() == 0
    assert run.outcome["verdict"] == "done" and run.outcome["data"] == {"summary": "s"}


def test_result_retry_then_done(tmp_path, monkeypatch):
    run = Run(tmp_path, monkeypatch, retried("structured_null", "structured"), result_retries=1)
    assert run.go() == 0
    assert run.outcome["verdict"] == "done"
    users = [m for m in run.received() if m["type"] == "user"]
    assert len(users) == 2 and "StructuredOutput" in users[1]["message"]["content"]


def test_result_retry_then_failed(tmp_path, monkeypatch):
    run = Run(tmp_path, monkeypatch, retried("structured_null", "structured_null"), result_retries=1)
    assert run.go() == 0
    assert run.outcome["verdict"] == "failed" and run.outcome["data"]["errors"]
    assert len([m for m in run.received() if m["type"] == "user"]) == 2


def test_invalid_result_is_not_accepted(tmp_path, monkeypatch):
    lines = json.loads(json.dumps(recording("structured")))
    for line in lines:
        message = line["msg"]
        if message.get("type") == "result":
            message["structured_output"] = {"verdict": "wrong", "data": {}}
    run = Run(tmp_path, monkeypatch, lines, result_retries=0)
    assert run.go() == 0
    assert run.outcome["verdict"] == "failed" and any("verdict" in e for e in run.outcome["data"]["errors"])


def test_usage_from_result(tmp_path, monkeypatch):
    lines = recording("structured")
    usage = next(l["msg"]["usage"] for l in lines if l["msg"].get("type") == "result")
    run = Run(tmp_path, monkeypatch, lines)
    assert run.go() == 0
    expected = {"type": "usage", "input": usage["input_tokens"], "output": usage["output_tokens"], "cache_read": usage["cache_read_input_tokens"],
                "cache_write": usage["cache_creation_input_tokens"], "reasoning": 0}
    assert [e for e in run.events if e["type"] == "usage"] == [expected]
    assert run.outcome["usage"] == {k: v for k, v in expected.items() if k != "type"}


def test_rate_limit_event_to_limits(tmp_path, monkeypatch):
    lines = recording("structured")
    at = next(i for i, l in enumerate(lines) if l["msg"].get("type") == "assistant")
    lines.insert(at, recording("rate_limit")[0])
    run = Run(tmp_path, monkeypatch, lines)
    assert run.go() == 0
    assert [e for e in run.events if e["type"] == "limits"] == [
        {"type": "limits", "windows": [{"kind": "session", "percent": 42.0, "resets_at": 1900000000}]}]


def test_sigterm_interrupts(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    log = tmp_path / "fake.log"
    binary = tmp_path / "claude"
    binary.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{HERE / "fake_claude.py"}" "$@"\n')
    binary.chmod(0o755)
    spec = base_spec(endpoint=None, tools=(), mcp_servers={}, folder=str(tmp_path), tmpdir=str(tmp_path), hooks=(), resume=None,
                     client={"binary": str(binary), "write_mode": "bypassPermissions", "read_mode": "acceptEdits"})
    protocol.write_run(home, spec)
    env = {**os.environ, "PYTHONPATH": ROOT, "FAKE_CLAUDE_SCRIPT": str(write_script(tmp_path / "s.jsonl", recording("interrupt"))),
           "FAKE_CLAUDE_LOG": str(log)}
    process = subprocess.Popen([sys.executable, "-P", "-m", "vataga.agents.claude", "run", str(home)], stdin=subprocess.PIPE, env=env,
                               stderr=subprocess.PIPE, text=True)
    process.stdin.write("{}")
    process.stdin.close()
    deadline = time.time() + 20
    while time.time() < deadline and not [e for e in protocol.read_events(home) if e["type"] == "message"]:
        time.sleep(0.05)
    process.send_signal(signal.SIGTERM)
    assert process.wait(timeout=20) == 0, process.stderr.read()
    assert protocol.read_outcome(home)["verdict"] == "stopped"
    sent = [e["received"] for e in map(json.loads, log.read_text().splitlines()) if "received" in e]
    assert any(m["type"] == "control_request" and m["request"]["subtype"] == "interrupt" for m in sent)


def test_argv_names_the_model_without_its_provider():
    spec = base_spec(model="claude:sonnet", resume=None)
    words = claude.argv(spec, {"binary": "claude", "write_mode": "w", "read_mode": "r"})
    assert words[words.index("--model") + 1] == "sonnet"


def test_argv_read_mode(tmp_path):
    spec = base_spec(permission="read", model="m", effort="high", title="T", resume=None, verdicts=("done",), result_schema=None, mcp_servers={})
    client = {"binary": "claude", "write_mode": "bypassPermissions", "read_mode": "acceptEdits"}
    assert claude.argv(spec, client) == [
        "claude", "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose", "--model", "m", "--effort", "high",
        "--permission-mode", "acceptEdits", "--permission-prompt-tool", "stdio", "--name", "T", "--json-schema", json.dumps(protocol.result_schema(spec))]
    assert claude.argv(base_spec(permission="write", resume=None), client)[claude.argv(base_spec(permission="write", resume=None), client).index("--permission-mode") + 1] == "bypassPermissions"


def test_resume_argv():
    client = {"binary": "claude", "write_mode": "w", "read_mode": "r"}
    assert claude.argv(base_spec(resume="abc"), client)[-2:] == ["--resume", "abc"]
    assert "--resume" not in claude.argv(base_spec(resume=None), client)


def test_config_dir_reaches_the_client(tmp_path, monkeypatch):
    run = Run(tmp_path, monkeypatch, recording("structured"))
    assert run.go() == 0
    assert json.loads(run.log.read_text().splitlines()[0])["config_dir"] == str(tmp_path / "cfg")


def test_describe_lists_skills(tmp_path, monkeypatch):
    run = Run(tmp_path, monkeypatch, recording("describe"))
    answer = claude.describe(run.spec.client)
    skills = next(l["msg"]["skills"] for l in recording("describe") if l["msg"].get("subtype") == "init")
    assert answer["skills"] == skills and "code-review" in skills and answer["protocol"] == 1
    assert answer["capabilities"] == {"isolates": True, "endpoint": False, "mcp": True, "usage": True, "limits": True,
                                      "events": ["before_tool", "after_tool", "prompt"]}
    assert run.argv() == ["-p", "/usage", "--output-format", "stream-json", "--verbose"]
    assert answer["version"].startswith("2.")


def test_secret_masked_in_events(tmp_path, monkeypatch):
    raw = json.dumps(recording("hook_allow")).replace("ran it", "token tok-SECRET-1 leaked").replace("echo hi", "echo tok-SECRET-1")
    run = Run(tmp_path, monkeypatch, json.loads(raw))
    assert run.go({"hidden": ["tok-SECRET-1"], "secret_env": {"K": "tok-SECRET-2"}}) == 0
    text = (run.home / "events.jsonl").read_text() + (run.home / "outcome.json").read_text()
    assert "tok-SECRET-1" not in text and "***" in text
    assert json.loads(run.log.read_text().splitlines()[0])["env"]["K"] == "tok-SECRET-2"      # the client's tools see the value


def test_chat_kind_no_schema(tmp_path, monkeypatch):
    run = Run(tmp_path, monkeypatch, recording("hook_allow"), kind="chat")
    assert run.go() == 0
    assert "--json-schema" not in run.argv()
    assert run.outcome["verdict"] == "replied" and run.outcome["data"] == {}
    assert [e["text"] for e in run.events if e["type"] == "message"][-1] == "ran it"
    assert len([m for m in run.received() if m["type"] == "user"]) == 1


def test_client_without_a_result_is_a_failed_run(tmp_path, monkeypatch):
    lines = [l for l in recording("structured") if l["msg"].get("type") != "result"]
    run = Run(tmp_path, monkeypatch, lines)
    assert run.go() == 1
    assert run.outcome is None and (run.home / "exit").read_text() == "1"


def test_after_tool_failure_replaces_the_output_in_its_shape(tmp_path, monkeypatch):
    run = Run(tmp_path, monkeypatch, recording("hook_allow"))
    spec = run.spec.__class__(**{**run.spec.__dict__, "hooks": (hook("scrub", "crash", event="after_tool"),)})
    assert run.go(spec=spec) == 0
    updated = responses(run)[1]["hookSpecificOutput"]["updatedToolOutput"]
    assert updated["stdout"] == "hook scrub failed: boom happened" and updated["stderr"] == "" and "interrupted" in updated


def permission_script(tool, tool_input):
    """Hand-written, not recorded: the client asks `can_use_tool` over stdio, the host answers, the turn ends."""
    base = recording("structured")
    result = next(l for l in base if l["msg"].get("type") == "result")
    init = next(l for l in base if l["msg"].get("subtype") == "init")
    ask = {"type": "control_request", "request_id": "perm-1", "request": {"subtype": "can_use_tool", "tool_name": tool,
                                                                          "input": tool_input, "tool_use_id": "toolu_perm"}}
    return [{"dir": "to", "msg": {"type": "user", "message": {"role": "user", "content": "go"}}}, init,
            {"dir": "from", "msg": ask},
            {"dir": "to", "msg": {"type": "control_response", "response": {"subtype": "success", "request_id": "perm-1", "response": {}}}},
            result]


def test_argv_asks_permissions_over_stdio():
    client = {"binary": "claude", "write_mode": "w", "read_mode": "r"}
    words = claude.argv(base_spec(resume=None), client)
    assert words[words.index("--permission-prompt-tool") + 1] == "stdio"


def test_unknown_permission_request_is_denied(tmp_path, monkeypatch):
    run = Run(tmp_path, monkeypatch, permission_script("MysteryTool", {"x": 1}))
    assert run.go() == 0
    answer = responses(run)[-1]
    assert answer["behavior"] == "deny" and "MysteryTool" in answer["message"]


def test_permission_request_for_a_question_is_denied_with_the_reply(tmp_path, monkeypatch):
    run = Run(tmp_path, monkeypatch, permission_script("AskUserQuestion", {"questions": [{"question": "Which?", "options": []}]}))
    assert run.go() == 0
    assert responses(run)[-1] == {"behavior": "deny", "message": run.spec.question_reply}
    assert any(e["type"] == "question" for e in run.events)


def test_permission_request_for_shell_is_judged_by_the_hooks(tmp_path, monkeypatch):
    run = Run(tmp_path, monkeypatch, permission_script("Bash", {"command": "ls"}))
    spec = run.spec.__class__(**{**run.spec.__dict__, "hooks": (hook("gate", "deny_exit_2"),)})
    assert run.go(spec=spec) == 0
    assert responses(run)[-1] == {"behavior": "deny", "message": "no shell today"}


def test_permission_request_for_shell_is_allowed_without_hooks(tmp_path, monkeypatch):
    run = Run(tmp_path, monkeypatch, permission_script("Edit", {"file_path": "a"}))
    assert run.go() == 0
    assert responses(run)[-1] == {"behavior": "allow", "updatedInput": {"file_path": "a"}}


def test_describe_reports_limits_command():
    assert claude.CAPABILITIES["limits"] is True


# --- the failure kind of a failed turn (ADR 0009 decisions 1 and 6) ---------------------------------------------------------------------------

def error_run(tmp_path, monkeypatch, messages):
    lines = [{"dir": "to", "msg": {"type": "user", "message": {"role": "user", "content": "go"}}}]
    lines += [{"dir": "from", "msg": message} for message in messages]
    return Run(tmp_path, monkeypatch, lines)


def test_rejected_rate_limit_event_is_a_limit_of_the_provider(tmp_path, monkeypatch):
    run = error_run(tmp_path, monkeypatch, [
        {"type": "rate_limit_event", "rate_limit_info": {"status": "rejected", "resetsAt": 1900000000,
                                                         "rateLimitType": "five_hour", "utilization": 1.0}},
        {"type": "result", "subtype": "error_during_execution", "is_error": True, "api_error_status": 429,
         "result": "429", "session_id": "s"},
    ])
    assert run.go() == 0
    assert run.outcome["verdict"] == "failed"
    assert run.outcome["failure"] == {"kind": "limit", "scope": "provider", "retry_after": 1900000000,
                                      "stage": None, "detail": "429"}


@pytest.mark.parametrize("status,kind,scope", [(401, "auth", None), (403, "auth", None), (500, "unavailable", None),
                                               (529, "unavailable", None), (413, "too large", None)])
def test_the_api_error_status_of_the_result(tmp_path, monkeypatch, status, kind, scope):
    run = error_run(tmp_path, monkeypatch, [
        {"type": "result", "subtype": "error_during_execution", "is_error": True, "api_error_status": status,
         "result": f"HTTP {status}", "session_id": "s"},
    ])
    assert run.go() == 0
    assert run.outcome["failure"]["kind"] == kind and run.outcome["failure"]["scope"] == scope


def test_a_prompt_that_is_too_long_is_too_large(tmp_path, monkeypatch):
    run = error_run(tmp_path, monkeypatch, [
        {"type": "result", "subtype": "error_during_execution", "is_error": True, "api_error_status": None,
         "result": "prompt is too long: 300000 tokens > 200000 tokens", "session_id": "s"},
    ])
    assert run.go() == 0
    assert run.outcome["failure"]["kind"] == "too large"


def test_a_failed_turn_with_no_valid_result_is_of_kind_no_result(tmp_path, monkeypatch):
    run = error_run(tmp_path, monkeypatch, [
        {"type": "result", "subtype": "success", "is_error": False, "api_error_status": None, "result": "not json",
         "structured_output": {"verdict": "nope", "data": {}}, "session_id": "s"},
    ])
    assert run.go() == 0
    assert run.outcome["verdict"] == "failed"
    assert run.outcome["failure"]["kind"] == "no result"


def test_rejected_limit_without_reset(tmp_path, monkeypatch):
    run = error_run(tmp_path, monkeypatch, [{"type": "rate_limit_event", "rate_limit_info": {"status": "rejected"}}, {"type": "result", "subtype": "error_during_execution", "is_error": True, "result": "refused"}])
    run.go()
    assert run.outcome["failure"]["kind"] == "limit"
    assert run.outcome["failure"]["retry_after"] is None


def test_session_is_persisted(tmp_path, monkeypatch):
    run = Run(tmp_path, monkeypatch, recording("structured"))
    run.go()
    assert (run.home / "session").read_text() == run.outcome["session"]


def test_refused_resume_result_has_resume_stage(tmp_path, monkeypatch):
    run = error_run(tmp_path, monkeypatch, [{"type": "result", "subtype": "error_during_execution", "is_error": True,
                                             "result": "No conversation found with session ID: missing"}])
    spec = run.spec.__class__(**{**run.spec.__dict__, "resume": "missing"})
    assert run.go(spec=spec) == 0
    assert run.outcome["failure"]["stage"] == "resume"


def test_refused_resume_on_stderr_has_resume_stage(tmp_path, monkeypatch):
    run = error_run(tmp_path, monkeypatch, [])
    binary = Path(run.spec.client["binary"])
    binary.write_text('#!/bin/sh\necho "No conversation found with session ID: missing" >&2\nexit 1\n')
    spec = run.spec.__class__(**{**run.spec.__dict__, "resume": "missing"})
    assert run.go(spec=spec) == 0
    assert run.outcome["failure"]["stage"] == "resume"
