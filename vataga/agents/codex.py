"""The Codex adapter (C3): one Codex thread driven over `codex app-server` (JSON-RPC lines on stdio).

`python -m vataga.agents.codex run <home>` runs the spec in `<home>/run.json`. The approval policy makes the server ask before
every command and every file change; each ask is judged by the repository's hooks (`hooks.run_hooks`). A refusal is answered
`decline` and its message is sent to the model as a steer into the same turn, because `decline` alone tells the model only
"rejected by user" (`tests/agents/data/codex_decline.jsonl`).
"""
import json
import os
import queue
import shlex
import subprocess
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path

import vataga

from . import cli, hooks, protocol

REQUIRES = ("jsonschema",)
CAPABILITIES = {"isolates": True, "endpoint": True, "mcp": True, "usage": True, "limits": True, "events": ["before_tool", "prompt"]}
DEFAULTS = {"binary": "codex", "write_mode": "danger-full-access", "read_mode": "workspace-write", "approval_policy": "untrusted"}
PROVIDER = "vataga"
KEY_ENV = "VATAGA_ENDPOINT_KEY"
_STOP = threading.Event()


def interrupt() -> None:
    """The SIGTERM handler: the run loop sees the flag, interrupts the turn and reports `stopped`."""
    _STOP.set()


class AppServerError(Exception):
    pass


class AppServerRefusal(AppServerError):
    pass


def _policy(client: dict):
    value = client.get("approval_policy", DEFAULTS["approval_policy"])
    if isinstance(value, str) and value.lstrip().startswith("{"):
        value = json.loads(value)
    return value


def _env(extra: dict | None = None) -> dict:
    return {**os.environ, **(extra or {}), "PYTHONPATH": str(Path(vataga.__file__).resolve().parent.parent)}


class Server:
    """A `codex app-server` process: requests by id, notifications and server requests on a queue."""

    def __init__(self, client: dict, cwd: str | None = None, env: dict | None = None):
        argv = [client.get("binary") or DEFAULTS["binary"], "app-server"]
        self.proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                                     cwd=cwd, env=_env(env), start_new_session=True)
        self.messages: queue.Queue = queue.Queue()
        self.number = 0
        self.lock = threading.Lock()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        for line in self.proc.stdout:
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if isinstance(message, dict):
                self.messages.put(message)
        self.messages.put(None)

    def send(self, message: dict) -> None:
        with self.lock:
            try:
                self.proc.stdin.write(json.dumps(message) + "\n")
                self.proc.stdin.flush()
            except (OSError, ValueError):
                pass        # the reader reports the death of the server

    def request(self, method: str, params: dict | None = None) -> int:
        self.number += 1
        self.send({"id": self.number, "method": method, **({"params": params} if params is not None else {})})
        return self.number

    def notify(self, method: str) -> None:
        self.send({"method": method})

    def respond(self, request_id, result) -> None:
        self.send({"id": request_id, "result": result})

    def fail(self, request_id, code: int, message: str) -> None:
        self.send({"id": request_id, "error": {"code": code, "message": message}})

    def next(self, timeout: float = 0.2):
        """The next message, `False` when none came in time, `None` when the server is gone."""
        try:
            return self.messages.get(timeout=timeout)
        except queue.Empty:
            return False

    def call(self, method: str, params: dict | None = None, hold: list | None = None, timeout: float = 60):
        """The result of one request; other messages seen meanwhile go to `hold`, or are dropped."""
        wanted = self.request(method, params)
        end = threading.Event()
        timer = threading.Timer(timeout, end.set)
        timer.start()
        try:
            while not end.is_set():
                message = self.next()
                if message is None:
                    raise AppServerError("codex app-server closed")
                if message is False:
                    continue
                if message.get("id") == wanted and "method" not in message:
                    if "error" in message:
                        raise AppServerRefusal(f"{method}: {message['error'].get('message') if isinstance(message['error'], dict) else message['error']}")
                    return message.get("result") or {}
                if hold is not None:
                    hold.append(message)
        finally:
            timer.cancel()
        raise AppServerError(f"{method}: no answer in {timeout}s")

    def start(self) -> dict:
        found = self.call("initialize", {"clientInfo": {"name": "vataga", "version": "1"}, "capabilities": {"experimentalApi": True}})
        self.notify("initialized")
        return found

    def close(self) -> None:
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()


# --- describe and limits -----------------------------------------------------------------------------------------------

def describe(client: dict) -> dict:
    server = Server(client)
    try:
        info = server.start()
        listed = server.call("skills/list", {})
        plugin_names = set()
        marketplaces = server.call("plugin/list", {}).get("marketplaces", [])
        for marketplace in marketplaces:
            for plugin in marketplace.get("plugins", []):
                if not plugin.get("installed") or not plugin.get("enabled"):
                    continue
                params = {"pluginName": plugin["name"]}
                if marketplace.get("path"):
                    params["marketplacePath"] = marketplace["path"]
                else:
                    params["remoteMarketplaceName"] = marketplace["name"]
                detail = server.call("plugin/read", params).get("plugin", {})
                plugin_names.update(f"{plugin['name']}:{skill['name']}" for skill in detail.get("skills", [])
                                    if skill.get("enabled", True) and skill.get("name"))
    finally:
        server.close()
    names = sorted({skill["name"] for entry in listed.get("data", []) for skill in entry.get("skills", []) if skill.get("enabled", True) and skill.get("name")})
    names = sorted(set(names) | plugin_names)
    agent = str(info.get("userAgent") or "")
    version = agent.split("/", 1)[1].split(" ", 1)[0] if "/" in agent else agent
    return {"protocol": protocol.PROTOCOL, "capabilities": dict(CAPABILITIES), "skills": names, "plugin": None, "hook_timeout": None,
            "version": version}


def _codex_failure(error: dict, window_reset: float | None) -> dict:
    """The failure of a failed Codex turn: the code of its turn/completed error, else the HTTP status the error carries."""
    info = error.get("codexErrorInfo") or {}
    detail = str(error.get("message") or "the turn failed")[:500]
    status, code = None, None
    if isinstance(info, dict):
        for key in ("httpConnectionFailed", "responseStreamConnectionFailed", "responseStreamDisconnected",
                    "responseTooManyFailedAttempts"):
            inner = info.get(key)
            if isinstance(inner, dict):
                status = inner.get("httpStatusCode")
                break
        if "httpConnectionFailed" in info or any(key in info for key in ("responseStreamConnectionFailed", "responseStreamDisconnected",
                                                                        "responseTooManyFailedAttempts")):
            code = "httpConnectionFailed"
        else:
            code = info.get("code") or info.get("type")
    elif isinstance(info, str):
        code = info
    if code == "usageLimitExceeded":
        return {"kind": "limit", "scope": "provider", "retry_after": window_reset, "stage": None, "detail": detail}
    if code == "unauthorized":
        return {"kind": "auth", "scope": None, "retry_after": None, "stage": None, "detail": detail}
    if code == "contextWindowExceeded":
        return {"kind": "too large", "scope": "model", "retry_after": None, "stage": None, "detail": detail}
    if isinstance(status, int) and 500 <= status <= 599:
        return {"kind": "unavailable", "scope": None, "retry_after": None, "stage": None, "detail": detail}
    if code in ("serverOverloaded", "internalServerError", "httpConnectionFailed", "responseStreamConnectionFailed", "responseStreamDisconnected", "responseTooManyFailedAttempts"):
        return {"kind": "unavailable", "scope": None, "retry_after": None, "stage": None, "detail": detail}
    return {"kind": "client", "scope": None, "retry_after": None, "stage": None, "detail": detail}


def _windows(limits: dict) -> list[dict]:
    found = []
    for kind in ("primary", "secondary"):
        window = limits.get(kind)
        if isinstance(window, dict) and isinstance(window.get("usedPercent"), (int, float)):
            reset = window.get("resetsAt")
            found.append({"kind": kind, "percent": int(window["usedPercent"]),
                          "resets_at": datetime.fromtimestamp(reset, timezone.utc).isoformat() if reset else None})
    return found


def limits(client: dict) -> dict:
    server = Server(client)
    try:
        server.start()
        result = server.call("account/rateLimits/read")
    finally:
        server.close()
    raw = result.get("rateLimits")
    if not isinstance(raw, dict):
        raise AppServerError("codex app-server returned no rate limits")
    credits = raw.get("credits") if isinstance(raw.get("credits"), dict) else {}
    return {"windows": _windows(raw),
            "credits": {"ordinary_allowed": result.get("ordinaryUsageAllowed") is not False,
                        "reached_type": raw.get("rateLimitReachedType") or None,
                        "spend_control_reached": bool(raw.get("spendControlReached")),
                        "has_credits": bool(credits.get("hasCredits"))}}


# --- run ---------------------------------------------------------------------------------------------------------------

def _command(text: str) -> str:
    """The command the model wrote: the server shows it wrapped as `/bin/bash -lc <command>`."""
    try:
        words = shlex.split(text)
    except ValueError:
        return text
    return words[2] if len(words) == 3 and words[1] in ("-lc", "-c") and Path(words[0]).name in ("bash", "sh", "zsh") else text


class Run:
    def __init__(self, home: Path, spec: protocol.RunSpec, secrets: dict):
        self.home, self.spec, self.secrets = home, spec, secrets
        self.secret_env = dict(secrets.get("secret_env", {}))
        self.session: str | None = None
        self.turn: str | None = None
        self.usage = {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0, "reasoning": 0}
        self.seen_usage = False
        self.decisions: dict[str, str] = {}
        self.final: str | None = None
        self.last_message: str | None = None
        self.error: str = ""
        self.error_info: dict = {}          # the turn/completed error object, with its codexErrorInfo
        self.window_reset: float | None = None      # the resetsAt of the last spent window the app-server reported

    def event(self, **event) -> None:
        protocol.append_event(self.home, event)

    # configuration
    def sandbox(self) -> str:
        client = self.spec.client
        return client.get("write_mode" if self.spec.permission == "write" else "read_mode") or DEFAULTS[f"{self.spec.permission}_mode"]

    def thread_params(self) -> dict:
        spec = self.spec
        params = {"model": spec.client.get("model") or spec.model.partition(":")[2] or spec.model, "cwd": spec.folder, "sandbox": self.sandbox(), "approvalPolicy": _policy(spec.client),
                  "approvalsReviewer": "user"}
        config: dict = {}
        if spec.endpoint:
            provider = {"name": PROVIDER, "base_url": spec.endpoint.url, "wire_api": "responses"}
            if spec.endpoint.key_file:
                provider["env_key"] = KEY_ENV
            config = {"model_provider": PROVIDER, "model_providers": {PROVIDER: provider}}
        if spec.mcp_servers:        # `thread/start` and `thread/resume` both carry it: the servers live in this run's thread only
            config["mcp_servers"] = {name: {"command": server.command, "args": list(server.args)} for name, server in spec.mcp_servers.items()}
        params["config"] = config
        return params

    def server_env(self) -> dict:
        env = {**self.spec.tool_env, **self.secret_env, "TMPDIR": self.spec.tmpdir, "VATAGA_RUN_HOME": str(self.home)}
        endpoint = self.spec.endpoint
        if endpoint and endpoint.key_file:
            key = Path(endpoint.key_file).read_text().strip()
            env[KEY_ENV] = key
            protocol.hide([*self.secrets.get("hidden", []), *self.secret_env.values(), key])
        return env

    # hooks
    def judge(self, kind: str, tool_input: dict):
        return hooks.run_hooks(self.home, self.spec, self.secret_env, "before_tool", kind, tool_input, self.session)

    def refuse(self, server: Server, request_id, message: str, result_for_decline) -> None:
        if self.turn and self.session:
            server.request("turn/steer", {"threadId": self.session, "expectedTurnId": self.turn,
                                          "input": [{"type": "text", "text": message}]})
        server.respond(request_id, result_for_decline)

    # server requests
    def on_request(self, server: Server, message: dict) -> None:
        method, params, request_id = message["method"], message.get("params") or {}, message["id"]
        item = params.get("itemId")
        if method == "item/commandExecution/requestApproval":
            decision = self.judge("shell", {"command": _command(str(params.get("command") or "")),
                                            "workdir": params.get("cwd") or self.spec.folder})
            self.decisions[item] = "allow" if decision.allow else "deny"
            if decision.allow:
                server.respond(request_id, {"decision": "accept"})
            else:
                self.refuse(server, request_id, decision.message or "refused", {"decision": "decline"})
        elif method == "item/fileChange/requestApproval":
            paths = self.changes.get(item, [])
            tool_input = {"file_path": paths[0] if paths else "", "paths": paths, "workdir": self.spec.folder}
            decision = self.judge("edit", tool_input)
            self.decisions[item] = "allow" if decision.allow else "deny"
            if decision.allow:
                server.respond(request_id, {"decision": "accept"})
            else:
                self.refuse(server, request_id, decision.message or "refused", {"decision": "decline"})
        elif method == "item/tool/requestUserInput":
            answers = {}
            for question in params.get("questions", []):
                options = [o.get("label") for o in question.get("options") or [] if isinstance(o, dict)]
                self.event(type="question", text=question.get("question", ""), options=options, reply=self.spec.question_reply)
                answers[question["id"]] = {"answers": [self.spec.question_reply]}
            server.respond(request_id, {"answers": answers})
        elif method == "item/permissions/requestApproval":
            server.respond(request_id, {"permissions": {}, "scope": "turn"})
        elif method == "mcpServer/elicitation/request":
            server.respond(request_id, {"action": "decline"})
        elif method in ("execCommandApproval", "applyPatchApproval"):
            server.respond(request_id, {"decision": "denied"})
        else:
            server.fail(request_id, -32601, f"vataga does not answer {method}")

    changes: dict

    # notifications
    def on_notification(self, message: dict) -> None:
        method, params = message["method"], message.get("params") or {}
        if method == "item/started":
            item = params.get("item") or {}
            if item.get("type") == "fileChange":
                self.changes[item.get("id")] = [c.get("path", "") for c in item.get("changes") or [] if isinstance(c, dict)]
        elif method == "item/completed":
            item = params.get("item") or {}
            if item.get("type") == "agentMessage":
                self.last_message = item.get("text") or ""
                self.event(type="message", text=self.last_message)
            elif item.get("type") in ("commandExecution", "fileChange"):
                kind = "shell" if item["type"] == "commandExecution" else "edit"
                denied = item.get("status") in ("declined", "failed") and self.decisions.get(item.get("id")) == "deny"
                shown = {"command": _command(str(item.get("command") or "")), "workdir": item.get("cwd")} if kind == "shell" \
                    else {"paths": self.changes.get(item.get("id"), [])}
                self.event(type="tool", name="exec_command" if kind == "shell" else "apply_patch", kind=kind, input=shown,
                           decision="deny" if denied else self.decisions.get(item.get("id"), "allow"),
                           output_sha=protocol.sha256(item.get("aggregatedOutput")) if kind == "shell" and item.get("aggregatedOutput") is not None else None)
        elif method == "thread/tokenUsage/updated":
            last = (params.get("tokenUsage") or {}).get("last") or {}
            cached = int(last.get("cachedInputTokens") or 0)
            step = {"input": max(int(last.get("inputTokens") or 0) - cached, 0), "output": int(last.get("outputTokens") or 0),
                    "cache_read": cached, "cache_write": int(last.get("cacheWriteInputTokens") or 0),
                    "reasoning": int(last.get("reasoningOutputTokens") or 0)}
            self.seen_usage = True
            for key, value in step.items():
                self.usage[key] += value
            self.event(type="usage", **step)
        elif method == "account/rateLimits/updated":
            windows = _windows(params.get("rateLimits") or {})
            self.event(type="limits", windows=windows)
            self.window_reset = None
            for key in ("primary", "secondary"):
                window = (params.get("rateLimits") or {}).get(key)
                if isinstance(window, dict) and isinstance(window.get("usedPercent"), (int, float)) and window["usedPercent"] >= 100:
                    reset = window.get("resetsAt")
                    if isinstance(reset, (int, float)) and not isinstance(reset, bool):
                        self.window_reset = reset
                        break

    # one turn
    def turn_over(self, server: Server, prompt: str) -> str:
        """Runs one turn; its status: `completed`, `interrupted` or `failed`. The final message is left in `self.last_message`."""
        self.last_message = None
        params = {"threadId": self.session, "input": [{"type": "text", "text": prompt}]}
        if self.spec.effort:
            params["effort"] = self.spec.effort
        wanted, interrupted = server.request("turn/start", params), False
        status = None
        while status is None:
            if _STOP.is_set() and not interrupted:
                interrupted = True
                if self.turn:
                    server.request("turn/interrupt", {"threadId": self.session, "turnId": self.turn})
                else:
                    return "interrupted"
            message = server.next()
            if message is False:
                continue
            if message is None:
                raise AppServerError("codex app-server closed during the turn")
            method = message.get("method")
            if method and "id" in message:
                self.on_request(server, message)
            elif method == "turn/started":
                self.turn = (message.get("params") or {}).get("turn", {}).get("id")
            elif method == "turn/completed":
                turn = (message.get("params") or {}).get("turn") or {}
                status = turn.get("status") or "completed"
                if status == "failed":
                    self.error_info = turn.get("error") or {}
                    self.error = str(self.error_info.get("message") or "the turn failed")
            elif method:
                self.on_notification(message)
            elif message.get("id") == wanted:
                if "error" in message:
                    raise AppServerError(f"turn/start: {message['error']}")
                self.turn = ((message.get("result") or {}).get("turn") or {}).get("id") or self.turn
        self.turn = None
        return status

    error = ""

    def outcome(self, verdict: str, data: dict | None = None, failure: dict | None = None) -> dict:
        result = {"verdict": verdict, "data": data or {}, "session": self.session,
                  "usage": dict(self.usage) if self.seen_usage else None}
        if failure is not None:
            result["failure"] = failure
        return result

    def run(self) -> dict:
        spec, self.changes = self.spec, {}
        _STOP.clear()
        server = Server(spec.client, cwd=spec.folder, env=self.server_env())
        try:
            server.start()
            params = self.thread_params()
            if spec.resume:
                try:
                    started = server.call("thread/resume", {"threadId": spec.resume, **params})
                except AppServerRefusal as error:
                    detail = str(error)[:500]
                    return self.outcome("failed", {"errors": [detail]}, failure={"kind": "client", "scope": None, "retry_after": None, "stage": "resume", "detail": detail})
            else:
                started = server.call("thread/start", params)
            self.session = (started.get("thread") or {}).get("id") or spec.resume
            if self.session:
                protocol.write_session(self.home, self.session)
            self.event(type="session", id=self.session)
            if spec.title:
                server.call("thread/name/set", {"threadId": self.session, "name": spec.title})
            prompt = spec.prompt
            gate = hooks.run_hooks(self.home, spec, self.secret_env, "prompt", "other", {}, self.session, prompt=prompt)
            if not gate.allow:
                return self.outcome("failed", {"errors": [gate.message or "the prompt was refused"]})
            if gate.context:
                prompt = f"{prompt}\n\n{gate.context}"
            retries = 0
            while True:
                status = self.turn_over(server, prompt)
                if status == "interrupted" or _STOP.is_set():
                    return self.outcome("stopped")
                if status == "failed":
                    return self.outcome("failed", {"errors": [self.error]},
                                        failure=_codex_failure(self.error_info, self.window_reset))
                if spec.kind == "chat":
                    return self.outcome("replied")
                errors = self.problems()
                if not errors:
                    return self.outcome(self.value["verdict"], self.value["data"])
                if retries >= spec.result_retries:
                    return self.outcome("failed", {"errors": errors},
                                        failure={"kind": "no result", "scope": None, "retry_after": None, "stage": None,
                                                 "detail": "; ".join(errors)[:500]})
                retries += 1
                prompt = ("Your final message was not a valid result:\n" + "\n".join(f"- {e}" for e in errors)
                          + "\nAnswer again with one JSON object only.")
        finally:
            server.close()

    value: dict

    def problems(self) -> list[str]:
        if not self.last_message:
            return ["the turn ended without a final message"]
        try:
            value = protocol.json_of(self.last_message)
        except ValueError as error:
            return [str(error)]
        errors = protocol.validate(self.spec, value)
        if not errors:
            self.value = value
        return errors


def run(home: Path, spec: protocol.RunSpec, secrets: dict) -> dict:
    return Run(Path(home), spec, secrets).run()


if __name__ == "__main__":
    raise SystemExit(cli.main(sys.modules[__name__], sys.argv[1:]))
