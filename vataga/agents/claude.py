"""The Claude Code adapter (C3): drives one `claude -p` session over its stream-json host protocol.

`python -m vataga.agents.claude run <home>` sends the prompt, answers the client's hook callbacks with `hooks.run_hooks`,
writes `session`/`message`/`tool`/`usage`/`question`/`limits` events, and turns the client's structured output into the
outcome. Everything it needs is in `run.json`, the stdin payload and the `client` table; it reads no vataga settings.
"""
import hashlib
import json
import os
import queue
import subprocess
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path

import vataga

from . import hooks, protocol
from .cli import main as _main

REQUIRES = ("jsonschema",)      # nothing else: the host protocol is plain JSON lines
DESCRIBE_TIMEOUT = 60           # seconds for the `/usage` probe of `describe`
CLOSE_WAIT = 5                  # seconds the client gets to exit after its stdin closes, before it is killed
POLL = 0.2                      # seconds between looks at the stop flag while the client is silent
CAPABILITIES = {"isolates": True, "endpoint": False, "mcp": True, "usage": True, "limits": True,
                "events": ["before_tool", "after_tool", "prompt"]}
CALLBACKS = {"before": "before_tool", "after": "after_tool", "prompt": "prompt"}
HOOK_NAMES = {"before_tool": "PreToolUse", "after_tool": "PostToolUse", "prompt": "UserPromptSubmit"}
KINDS = {"Bash": "shell", "Read": "read", "Glob": "read", "Grep": "read", "Edit": "edit", "MultiEdit": "edit", "Write": "edit",
         "NotebookEdit": "edit"}
WINDOWS = {"five_hour": "session", "seven_day": "weekly_all", "seven_day_opus": "weekly_scoped", "seven_day_sonnet": "weekly_scoped"}
ASK = "AskUserQuestion"
RESULT_TOOL = "StructuredOutput"
STDERR_TAIL = 2000

_STOP = {"requested": False}


def interrupt() -> None:
    """SIGTERM: the run loop sees the flag and asks the client to stop its turn."""
    _STOP["requested"] = True


def argv(spec: protocol.RunSpec, client: dict) -> list[str]:
    """The client's command line; `spec.model` is the engine's `provider:model`, the client is given the model alone."""
    mode = client["write_mode"] if spec.permission == "write" else client["read_mode"]
    words = [client["binary"], "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose", "--model", spec.model.partition(":")[2] or spec.model]
    if spec.effort:
        words += ["--effort", spec.effort]
    words += ["--permission-mode", mode, "--permission-prompt-tool", "stdio", "--name", spec.title]
    if spec.kind == "role":
        words += ["--json-schema", json.dumps(protocol.result_schema(spec))]
    if spec.mcp_servers:        # for this run only: the client's own profile and configuration files are not touched
        words += ["--mcp-config", json.dumps({"mcpServers": {name: {"command": server.command, "args": list(server.args)} for name, server in spec.mcp_servers.items()}})]
    if spec.resume:
        words += ["--resume", spec.resume]
    return words


def _env(spec: protocol.RunSpec, secret_env: dict) -> dict:
    env = {**os.environ, **spec.tool_env, **secret_env, "TMPDIR": spec.tmpdir,
           "PYTHONPATH": str(Path(vataga.__file__).resolve().parent.parent)}
    if spec.client.get("config_dir"):
        env["CLAUDE_CONFIG_DIR"] = spec.client["config_dir"]
    return env


def describe(client: dict) -> dict:
    env = {**os.environ}
    if client.get("config_dir"):
        env["CLAUDE_CONFIG_DIR"] = client["config_dir"]
    done = subprocess.run([client["binary"], "-p", "/usage", "--output-format", "stream-json", "--verbose"], capture_output=True,
                          text=True, env=env, stdin=subprocess.DEVNULL, timeout=DESCRIBE_TIMEOUT)
    for line in done.stdout.splitlines():
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if isinstance(message, dict) and message.get("type") == "system" and message.get("subtype") == "init":
            return {"protocol": protocol.PROTOCOL, "capabilities": CAPABILITIES, "skills": list(message.get("skills") or []),
                    "plugin": None, "hook_timeout": None, "version": str(message.get("claude_code_version") or "")}
    raise RuntimeError(f"the client printed no system/init (exit {done.returncode}): {done.stderr.strip()[-300:]}")


LIMIT_KINDS = ("session", "weekly_all", "weekly_scoped")


def _moment(value):
    """A reset time of the report, as an ISO moment in UTC: the client prints an ISO text or epoch seconds."""
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, timezone.utc).isoformat()
    return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(timezone.utc).isoformat()


def limits(client: dict) -> dict:
    """The windows of the account's subscription, from the `usage_report` the client puts in the stream of `/usage` (no model turn).

    No report means the account is not on a subscription (API billing costs money): an error, so the pool closes."""
    env = {**os.environ}
    if client.get("config_dir"):
        env["CLAUDE_CONFIG_DIR"] = os.path.expanduser(client["config_dir"])
    done = subprocess.run([client["binary"], "-p", "/usage", "--output-format", "stream-json", "--verbose"], capture_output=True,
                          text=True, env=env, stdin=subprocess.DEVNULL, timeout=DESCRIBE_TIMEOUT)
    report, turns = None, 0
    for line in done.stdout.splitlines():
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if not isinstance(message, dict):
            continue
        if isinstance(message.get("usage_report"), dict):
            report = message["usage_report"]
        if message.get("type") == "result":
            turns = message.get("num_turns") or 0
            if isinstance(message.get("usage_report"), dict):
                report = message["usage_report"]
    if turns > 0:
        raise RuntimeError("the reading ran a model turn")
    found = ((report or {}).get("rate_limits") or {}).get("limits")
    if not isinstance(found, list):
        raise RuntimeError(f"not on the subscription: {(done.stderr.strip() or 'no usage report')[:120]}")
    windows = []
    for raw in found:
        percent = raw.get("percent", raw.get("used_percent")) if isinstance(raw, dict) else None
        if not isinstance(raw, dict) or raw.get("kind") not in LIMIT_KINDS or not isinstance(percent, (int, float)):
            continue
        windows.append({"kind": raw["kind"], "percent": percent, "resets_at": _moment(raw.get("resets_at"))})
    if not any(w["kind"] in ("session", "weekly_all") for w in windows):
        raise RuntimeError("no session or weekly window in the usage report")
    return {"windows": windows, "credits": None}


def _claude_failure(result: dict, rejected_reset: float | None, rejected: bool = False) -> dict:
    """The failure of a failed Claude turn: the API error status of its result, else the rejected rate limit, else client."""
    text = str(result.get("result") or result.get("subtype") or "the client reported an error")
    detail = text[:500]
    status = result.get("api_error_status")
    status = int(status) if isinstance(status, (int, float)) and not isinstance(status, bool) else None
    if status == 429 or rejected or rejected_reset is not None:
        return {"kind": "limit", "scope": "provider", "retry_after": rejected_reset, "stage": None, "detail": detail}
    if status in (401, 403):
        return {"kind": "auth", "scope": None, "retry_after": None, "stage": None, "detail": detail}
    if status == 529 or (status is not None and 500 <= status <= 599):
        return {"kind": "unavailable", "scope": None, "retry_after": None, "stage": None, "detail": detail}
    if status == 413 or "prompt is too long" in text:
        return {"kind": "too large", "scope": None, "retry_after": None, "stage": None, "detail": detail}
    return {"kind": "client", "scope": None, "retry_after": None, "stage": None, "detail": detail}


def _resume_refused(spec: protocol.RunSpec, text: str) -> bool:
    return bool(spec.resume and "no conversation found with session id" in text.lower())


def _text_of(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(block.get("text", "") for block in content if isinstance(block, dict))
    return json.dumps(content)


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _question(tool_input: dict) -> tuple[str, list[str]]:
    questions = [q for q in tool_input.get("questions") or [] if isinstance(q, dict)]
    options = [o.get("label", "") if isinstance(o, dict) else str(o) for q in questions for o in q.get("options") or []]
    return "\n".join(str(q.get("question", "")) for q in questions), options


class _Session:
    def __init__(self, home: Path, spec: protocol.RunSpec, secret_env: dict):
        self.home, self.spec, self.secret_env = home, spec, secret_env
        self.id: str | None = None
        self.usage: dict | None = None
        self.pending: dict[str, tuple[str, str, dict]] = {}      # tool_use_id -> (name, kind, input) of calls not yet reported
        self.asked: set[str] = set()
        self.interrupt_sent = False
        self.rejected = False
        self.rejected_reset: float | None = None      # the resetsAt of a rate_limit_event the account refused, if one came
        self.lines: queue.Queue = queue.Queue()
        self.stderr: list[str] = []
        self.process: subprocess.Popen | None = None

    # -- plumbing -----------------------------------------------------------------------------------------------------
    def start(self) -> None:
        command = argv(self.spec, self.spec.client)
        self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                        cwd=self.spec.folder, env=_env(self.spec, self.secret_env))
        threading.Thread(target=self._read_stdout, daemon=True).start()
        self.stderr_thread = threading.Thread(target=self._read_stderr, daemon=True)
        self.stderr_thread.start()

    def _read_stdout(self) -> None:
        for line in self.process.stdout:
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if isinstance(message, dict):
                self.lines.put(message)
        self.lines.put(None)

    def _read_stderr(self) -> None:
        for line in self.process.stderr:
            self.stderr.append(line)
            del self.stderr[:-50]

    def send(self, message: dict) -> None:
        try:
            self.process.stdin.write(json.dumps(message) + "\n")
            self.process.stdin.flush()
        except (BrokenPipeError, ValueError, OSError):
            pass            # the client is gone: the reader sees the end of its output

    def close(self) -> None:
        if self.process is None:
            return
        try:
            self.process.stdin.close()
        except OSError:
            pass
        try:
            self.process.wait(timeout=CLOSE_WAIT)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()

    def event(self, event: dict) -> None:
        protocol.append_event(self.home, event)

    def say(self, text: str) -> None:
        self.send({"type": "user", "message": {"role": "user", "content": text}})

    # -- the conversation ---------------------------------------------------------------------------------------------
    def initialize(self) -> None:
        events = {"before_tool", "after_tool"} | {h.event for h in self.spec.hooks if h.event == "prompt"}
        wanted = {HOOK_NAMES[e]: [{"matcher": "", "hookCallbackIds": [name]}] for name, e in CALLBACKS.items() if e in events}
        self.send({"type": "control_request", "request_id": "vataga-init", "request": {"subtype": "initialize", "hooks": wanted}})

    def turn(self, text: str) -> dict | None:
        """Send one user message and handle the client's output until its `result`; `None` when the client ended without one."""
        self.say(text)
        while True:
            if _STOP["requested"] and not self.interrupt_sent:
                self.interrupt_sent = True
                self.send({"type": "control_request", "request_id": "vataga-interrupt", "request": {"subtype": "interrupt"}})
            try:
                message = self.lines.get(timeout=POLL)
            except queue.Empty:
                continue
            if message is None:
                return None
            if message.get("type") == "result":
                return message
            self.handle(message)

    def handle(self, message: dict) -> None:
        kind = message.get("type")
        if kind == "system" and message.get("subtype") == "init" and self.id is None:
            self.id = message.get("session_id")
            if self.id:
                protocol.write_session(self.home, self.id)
            self.event({"type": "session", "id": self.id})
        elif kind == "assistant":
            for block in (message.get("message") or {}).get("content") or []:
                self.assistant_block(block)
        elif kind == "user":
            self.tool_results(message)
        elif kind == "control_request":
            self.callback(message)
        elif kind == "rate_limit_event":
            self.limits(message.get("rate_limit_info") or {})
            info = message.get("rate_limit_info") or {}
            if info.get("status") == "rejected":
                self.rejected = True
                self.rejected_reset = info.get("resetsAt")

    def assistant_block(self, block: dict) -> None:
        if block.get("type") == "text" and block.get("text"):
            self.event({"type": "message", "text": block["text"]})
        elif block.get("type") == "tool_use" and block.get("name") != RESULT_TOOL:
            name, tool_input = block["name"], block.get("input") or {}
            self.pending[block["id"]] = (name, KINDS.get(name, "other"), tool_input)
            if name == ASK:
                self.ask(block["id"], tool_input)

    def ask(self, call: str, tool_input: dict) -> None:
        if call in self.asked:
            return
        self.asked.add(call)
        text, options = _question(tool_input)
        self.event({"type": "question", "text": text, "options": options, "reply": self.spec.question_reply})

    def tool_results(self, message: dict) -> None:
        content = (message.get("message") or {}).get("content")
        for block in content if isinstance(content, list) else []:
            if isinstance(block, dict) and block.get("type") == "tool_result" and block.get("tool_use_id") in self.pending:
                name, kind, tool_input = self.pending.pop(block["tool_use_id"])
                self.event({"type": "tool", "name": name, "kind": kind, "input": tool_input, "decision": "allow",
                            "output_sha": _sha(_text_of(block.get("content")))})

    def limits(self, info: dict) -> None:
        percent = info.get("utilization")
        kind = info.get("rateLimitType")
        if kind is None or percent is None:
            return
        self.event({"type": "limits", "windows": [{"kind": WINDOWS.get(kind, kind), "percent": round(percent * 100, 2),
                                                   "resets_at": info.get("resetsAt")}]})

    # -- hooks --------------------------------------------------------------------------------------------------------
    def callback(self, message: dict) -> None:
        request = message.get("request") or {}
        if request.get("subtype") == "can_use_tool":
            self.answer(message, self.permission(request))
            return
        if request.get("subtype") != "hook_callback":
            self.answer(message, {})
            return
        data = request.get("input") or {}
        event = CALLBACKS.get(request.get("callback_id"), "before_tool")
        try:
            body = self.judge(event, data, request.get("tool_use_id") or data.get("tool_use_id"))
        except Exception as error:      # a bug on this side never lets a call through
            body = self.refusal(event, f"hook failed: {type(error).__name__}: {error}", data.get("tool_response"))
        self.answer(message, body)

    def permission(self, request: dict) -> dict:
        """The client asks whether it may use a tool: the hooks judge shell and edit calls, a question is refused with the reply,
        everything else (and any failure) is refused, so the client never waits on an unanswered request."""
        name, tool_input = request.get("tool_name") or "", request.get("input") or {}
        call = request.get("tool_use_id")
        try:
            if name == ASK:
                self.ask(call or "", tool_input)
                self.pending.pop(call, None)
                self.event({"type": "tool", "name": name, "kind": "other", "input": tool_input, "decision": "deny", "output_sha": None})
                return {"behavior": "deny", "message": self.spec.question_reply}
            kind = KINDS.get(name)
            if kind not in ("shell", "edit"):
                return {"behavior": "deny", "message": f"the {name or 'unknown'} request is not allowed in this run"}
            decision = hooks.run_hooks(self.home, self.spec, self.secret_env, "before_tool", kind, tool_input, self.id)
            if decision.allow:
                return {"behavior": "allow", "updatedInput": tool_input}
            self.pending.pop(call, None)
            self.event({"type": "tool", "name": name, "kind": kind, "input": tool_input, "decision": "deny", "output_sha": None})
            return {"behavior": "deny", "message": decision.message}
        except Exception as error:
            return {"behavior": "deny", "message": f"hook failed: {type(error).__name__}: {error}"}

    def answer(self, message: dict, body: dict) -> None:
        self.send({"type": "control_response", "response": {"subtype": "success", "request_id": message["request_id"], "response": body}})

    @staticmethod
    def refusal(event: str, reason: str, response=None) -> dict:
        if event == "prompt":
            return {"decision": "block", "reason": reason}
        if event == "after_tool":      # the replacement keeps the shape of the tool's output, or the client drops it
            shaped = {**response, "stdout": reason, "stderr": ""} if isinstance(response, dict) and "stdout" in response else reason
            return {"hookSpecificOutput": {"hookEventName": "PostToolUse", "updatedToolOutput": shaped}}
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": reason}}

    def judge(self, event: str, data: dict, call: str | None) -> dict:
        name = data.get("tool_name") or ""
        kind = KINDS.get(name, "other") if event != "prompt" else ""
        tool_input = data.get("tool_input") or {}
        if event == "before_tool" and name == ASK:
            self.ask(call or "", tool_input)
            self.pending.pop(call, None)
            self.event({"type": "tool", "name": name, "kind": kind, "input": tool_input, "decision": "deny", "output_sha": None})
            return self.refusal(event, self.spec.question_reply)
        decision = hooks.run_hooks(self.home, self.spec, self.secret_env, event, kind, tool_input, data.get("session_id") or self.id,
                                   response=data.get("tool_response"), prompt=data.get("prompt"))
        if event == "prompt":
            return {} if decision.allow else self.refusal(event, decision.message)
        if event == "before_tool":
            if not decision.allow:
                self.pending.pop(call, None)
                self.event({"type": "tool", "name": name, "kind": kind, "input": tool_input, "decision": "deny", "output_sha": None})
                return self.refusal(event, decision.message)
            return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": decision.context}} if decision.context else {}
        if not decision.allow:
            return self.refusal(event, decision.message, data.get("tool_response"))
        special: dict = {"hookEventName": "PostToolUse"}
        if decision.output is not None:
            special["updatedToolOutput"] = decision.output
        if decision.context:
            special["additionalContext"] = decision.context
        return {"hookSpecificOutput": special} if len(special) > 1 else {}

    # -- the result ---------------------------------------------------------------------------------------------------
    def account(self, result: dict) -> None:
        raw = result.get("usage") or {}
        usage = {"input": raw.get("input_tokens", 0), "output": raw.get("output_tokens", 0), "cache_read": raw.get("cache_read_input_tokens", 0),
                 "cache_write": raw.get("cache_creation_input_tokens", 0),
                 "reasoning": (raw.get("output_tokens_details") or {}).get("thinking_tokens", 0)}
        self.event({"type": "usage", **usage})
        self.usage = usage if self.usage is None else {k: self.usage[k] + v for k, v in usage.items()}

    def outcome(self, verdict: str, data: dict, failure: dict | None = None) -> dict:
        result = {"verdict": verdict, "data": data, "session": self.id, "usage": self.usage}
        if failure is not None:
            result["failure"] = failure
        return result


def run(home: Path, spec: protocol.RunSpec, secrets: dict) -> dict:
    _STOP["requested"] = False
    session = _Session(Path(home), spec, secrets.get("secret_env") or {})
    session.start()
    try:
        session.initialize()
        prompt, retries = spec.prompt, spec.result_retries
        while True:
            result = session.turn(prompt)
            if result is None:
                if _STOP["requested"]:
                    return session.outcome("stopped", {})
                session.stderr_thread.join(timeout=CLOSE_WAIT)
                detail = ''.join(session.stderr)[-STDERR_TAIL:].strip()
                if _resume_refused(spec, detail):
                    failure = {"kind": "client", "scope": None, "retry_after": None, "stage": "resume", "detail": detail[:500]}
                    return session.outcome("failed", {"errors": [detail]}, failure=failure)
                raise RuntimeError(f"the client ended without a result: {detail}")
            session.account(result)
            if _STOP["requested"]:
                return session.outcome("stopped", {})
            if result.get("is_error") or result.get("subtype") != "success":
                reason = str(result.get("result") or result.get("subtype") or "the client reported an error")
                failure = _claude_failure(result, session.rejected_reset, session.rejected)
                if _resume_refused(spec, reason):
                    failure["stage"] = "resume"
                return session.outcome("failed", {"errors": [reason]}, failure=failure)
            if spec.kind == "chat":
                return session.outcome("replied", {})
            value = result.get("structured_output")
            errors = ["the model did not call the StructuredOutput tool"] if value is None else protocol.validate(spec, value)
            if not errors:
                return session.outcome(value["verdict"], value["data"])
            if retries <= 0:
                return session.outcome("failed", {"errors": errors},
                                       failure={"kind": "no result", "scope": None, "retry_after": None, "stage": None,
                                                "detail": "; ".join(errors)[:500]})
            retries -= 1
            prompt = ("Your last answer is not a valid result: " + "; ".join(errors) +
                      ". Call the StructuredOutput tool now with an object that follows its schema.")
    finally:
        session.close()


if __name__ == "__main__":
    raise SystemExit(_main(sys.modules[__name__], sys.argv[1:]))
