"""The Hermes adapter (C3): one Hermes session driven over the host gateway's WebSocket (`hermes_gateway`).

`python -m vataga.agents.hermes run <home>` opens (or resumes) a session of the run's profile, writes the session map file the
vataga plugin looks for (C6), and serves `<home>/adapter.sock`: the plugin asks it about every tool call of the session, a
subagent's included, and the adapter judges each with the repository's hooks (`hooks.run_hooks`). Hermes asks the adapter two
things itself, a `clarify.request` and an `approval.request`; both are answered from settings.

What the gateway serves is recorded in `tests/agents/data/hermes_recorded.txt` and `tests/agents/data/hermes_<case>.jsonl`.
"""
import json
import os
import re
import socketserver
import subprocess
import sys
import threading
import uuid
from pathlib import Path

import vataga

from . import cli, hermes_gateway, hooks, protocol

REQUIRES = ("jsonschema", "websockets")
CAPABILITIES = {"isolates": False, "endpoint": True, "mcp": False, "usage": True, "limits": False, "events": ["before_tool", "after_tool", "prompt"]}
DEFAULTS = {"binary": "hermes", "approval_answer": "deny", "hook_wait": 20}
PLUGIN = 1                                  # the protocol number of the plugin this adapter speaks (C6)
PLUGIN_NAME = "vataga"
# the same root as `processes.STATE`'s parent and the plugin's `gate.SESSIONS`, never an environment variable
SESSIONS = Path.home() / ".local" / "state" / "vataga" / "hermes-sessions"
KINDS = {"terminal": "shell", "read_file": "read", "write_file": "edit", "patch": "edit"}
HOOK_TIMEOUT_DEFAULT = 30                   # Hermes' own `plugins.hook_callback_timeout` when the profile does not set it
LINE_MAX = 16 * 1024 * 1024
_STOP = threading.Event()


def interrupt() -> None:
    """The SIGTERM handler: the run loop sees the flag, interrupts the turn and reports `stopped`."""
    _STOP.set()


def _binary(client: dict) -> str:
    return client.get("binary") or DEFAULTS["binary"]


def _profile(client: dict) -> str | None:
    return client.get("profile") or None


# the failure kind and scope of each error_surface code Hermes gives; an unknown code reads as client
_HERMES_FAILURES = {
    "rate_limit": ("limit", None),
    "upstream_rate_limit": ("limit", "model"),
    "free_plan_limit": ("limit", "provider"),
    "usage_window": ("limit", "provider"),
    "free_tier_rate_limited": ("limit", "provider"),
    "free_tier_at_capacity": ("unavailable", None),
    "free_tier_outage": ("unavailable", None),
    "overloaded": ("unavailable", None),
    "server_error": ("unavailable", None),
    "timeout": ("unavailable", None),
    "stream_drop": ("unavailable", None),
    "upstream_blocked": ("unavailable", "model"),
    "region_blocked": ("unavailable", "model"),
    "provider_policy_blocked": ("unavailable", "model"),
    "auth_permanent": ("auth", "provider"),
    "billing": ("auth", "provider"),
    "billing_unverified": ("auth", "provider"),
    "auth": ("auth", "provider"),
    "free_tier_refused": ("auth", "provider"),
    "model_entitlement": ("auth", "model"),
    "model_not_found": ("auth", "model"),
    "context_overflow": ("too large", "model"),
    "payload_too_large": ("too large", "model"),
    "long_context_tier": ("too large", "model"),
}
DETAIL_MAX = 500


def _hermes_failure(surface: dict | None, error: str) -> dict:
    """The failure of a failed Hermes turn: the error_surface code and its reset, else the HTTP status in the error text."""
    surface = surface if isinstance(surface, dict) else {}
    code = surface.get("code")
    retry_after = surface.get("resets_at")
    if isinstance(retry_after, bool) or not isinstance(retry_after, (int, float)):
        retry_after = None                           # the failure field is epoch seconds
    if code:
        if code == "free_tier_rate_limited":
            retry_after = None                       # no retry_after for the free tier
        if code == "unknown" and re.search(r"HTTP 5\d\d", error or ""):
            kind, scope = "unavailable", None          # the classification Hermes could not make, but the status says 5xx
        else:
            kind, scope = _HERMES_FAILURES.get(code, ("client", None))
        return protocol.failure(kind, scope, retry_after, detail=(error or "")[:DETAIL_MAX])
    match = re.match(r"HTTP (\d{3})", error or "")       # no classification: the provider's HTTP status
    if match:
        status = int(match.group(1))
        if status == 429:
            return protocol.failure("limit", detail=(error or "")[:DETAIL_MAX])
        if status == 401:
            return protocol.failure("auth", detail=(error or "")[:DETAIL_MAX])
        if status == 403:
            return protocol.failure("unavailable", scope="model", detail=(error or "")[:DETAIL_MAX])
        if status == 413:
            return protocol.failure("too large", detail=(error or "")[:DETAIL_MAX])
        if 500 <= status <= 599:
            return protocol.failure("unavailable", detail=(error or "")[:DETAIL_MAX])
    return protocol.failure("client", detail=(error or "")[:DETAIL_MAX])


def _major(version) -> int | None:
    found = re.match(r"\s*v?(\d+)", str(version or ""))
    return int(found.group(1)) if found else None


# --- describe ----------------------------------------------------------------------------------------------------------

def _hook_timeout(client: dict) -> int | None:
    """The profile's `plugins.hook_callback_timeout`: Hermes' default when unset, `None` when it disables the timeout."""
    argv = [_binary(client), *(["-p", _profile(client)] if _profile(client) else []), "config", "get", "plugins.hook_callback_timeout"]
    done = subprocess.run(argv, capture_output=True, text=True, timeout=60)
    text = done.stdout.strip()
    if done.returncode != 0:
        return HOOK_TIMEOUT_DEFAULT         # "Config key not set"
    try:
        value = float(text.splitlines()[-1])
    except (ValueError, IndexError):
        raise RuntimeError(f"plugins.hook_callback_timeout is not a number: {text[-80:]}") from None
    return int(value) if value > 0 else None


def _version(client: dict) -> str:
    done = subprocess.run([_binary(client), "--version"], capture_output=True, text=True, timeout=60)
    found = re.search(r"v(\d+(?:\.\d+)*)", done.stdout)
    return found.group(1) if found else done.stdout.strip().splitlines()[0] if done.stdout.strip() else ""


def describe(client: dict) -> dict:
    gateway = hermes_gateway.connect(_profile(client), _binary(client))
    of_profile = {"profile": _profile(client)} if _profile(client) else {}
    try:
        listed = gateway.call("plugins.list", {}).get("plugins") or []
        skills = gateway.call("skills.manage", {"action": "list", **of_profile}).get("skills") or {}
        catalog = gateway.call("commands.catalog", of_profile)       # `skills.manage` leaves out the skills of plugins: here they are `/<plugin>:<skill>`
    finally:
        gateway.close()
    row = next((p for p in listed if isinstance(p, dict) and p.get("name") == PLUGIN_NAME and p.get("enabled") and not p.get("error")), None)
    if error := catalog.get("plugin_discovery_error"):
        raise RuntimeError(f"hermes cannot tell the skills of its plugins: {error}")
    of_plugins = {name.removeprefix("/") for name in catalog.get("skills") or {} if ":" in name}
    names = sorted({name for group in skills.values() for name in group} | of_plugins) if isinstance(skills, dict) else sorted(of_plugins)
    return {"protocol": protocol.PROTOCOL, "capabilities": dict(CAPABILITIES), "skills": names,
            "plugin": _major(row.get("version")) if row else None, "hook_timeout": _hook_timeout(client), "version": _version(client)}


def limits(client: dict) -> dict:
    raise RuntimeError("hermes reports no limit windows")


# --- the plugin's socket ------------------------------------------------------------------------------------------------

def _tool_input(tool: str, args: dict, folder: str) -> tuple[str, dict]:
    """`(kind, the C5 tool_input)` of one Hermes tool call."""
    kind = KINDS.get(tool, "other")
    if kind == "shell":
        return kind, {**args, "command": str(args.get("command") or ""), "workdir": args.get("workdir") or folder}
    if kind == "read":
        return kind, {**args, "file_path": str(args.get("path") or "")}
    if kind == "edit":
        path = args.get("path")
        if not path:                        # a `patch` in patch mode names its files in the patch text
            found = re.findall(r"^(?:\*\*\* (?:Update|Add|Delete) File: |\+\+\+ b?/?)(\S+)", str(args.get("patch") or ""), re.M)
            path = found[0] if found else ""
        return kind, {**args, "file_path": str(path), "workdir": folder}
    return kind, dict(args)


def _response(kind: str, result) -> object:
    """The `tool_response` of a finished call: a shell's `{"stdout", "stderr"}`, otherwise the result as JSON when it is."""
    try:
        value = json.loads(result) if isinstance(result, str) else result
    except ValueError:
        return result
    if kind == "shell" and isinstance(value, dict):
        return {"stdout": str(value.get("output") or ""), "stderr": str(value.get("error") or "")}
    return value


def _replacement(kind: str, result, output) -> str:
    """The text that replaces a tool's result for the model: a hook's output in the shape Hermes gave the result."""
    if isinstance(output, str):
        replaced = output
    elif kind == "shell" and isinstance(output, dict) and "stdout" in output:
        try:
            original = json.loads(result) if isinstance(result, str) else {}
        except ValueError:
            original = {}
        return json.dumps({**(original if isinstance(original, dict) else {}), "output": output.get("stdout", ""), "error": output.get("stderr") or None})
    else:
        replaced = json.dumps(output)
    return replaced


class _Handler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        run: "Run" = self.server.run
        line = self.rfile.readline(LINE_MAX)
        if not line:
            return
        try:
            request = json.loads(line)
            answer = run.answer(request)
        except Exception:               # no answer: the plugin refuses the call
            return
        self.wfile.write(json.dumps(answer).encode() + b"\n")


class _Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


# --- run ---------------------------------------------------------------------------------------------------------------

class Run:
    def __init__(self, home: Path, spec: protocol.RunSpec, secrets: dict):
        self.home, self.spec, self.secrets = home, spec, secrets
        self.secret_env = dict(secrets.get("secret_env", {}))
        self.session: str | None = None
        self.generation: int | None = None
        self.baseline = {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0, "reasoning": 0}
        self.last_usage: dict | None = None
        self.decisions: dict[str, list[str]] = {}       # (tool, args) -> the decisions of its calls the gate has judged, oldest first
        self.lock = threading.Lock()
        self.last_message: str | None = None
        self.error = ""
        self.map_file: Path | None = None
        self.stored: str | None = None
        self.value: dict = {}
        self.submitted = False      # a turn is in the gateway and has not ended
        self.running = False        # that turn has started

    def event(self, **event) -> None:
        protocol.append_event(self.home, event)

    # settings the adapter's client table carries
    def setting(self, key: str):
        return self.spec.client.get(key) or DEFAULTS[key]

    # the plugin's socket
    def tool_env(self) -> dict:
        return {**self.spec.tool_env, **self.secret_env, "TMPDIR": self.spec.tmpdir, "VATAGA_RUN_HOME": str(self.home),
                "PYTHONPATH": str(Path(vataga.__file__).resolve().parent.parent)}

    def answer(self, request: dict) -> dict:
        op, session = request.get("op"), request.get("session_id")
        tool, args = request.get("tool") or "", request.get("args") if isinstance(request.get("args"), dict) else {}
        if op == "env":
            return {"env": self.tool_env()}
        kind, tool_input = _tool_input(tool, args, self.spec.folder)
        if op == "before_tool":
            decision = hooks.run_hooks(self.home, self.spec, self.secret_env, "before_tool", kind, tool_input, session)
            key = json.dumps([tool, args], sort_keys=True, default=str)
            with self.lock:
                self.decisions.setdefault(key, []).append("allow" if decision.allow else "deny")
            if decision.allow:
                return {"action": "allow"}
            self.event(type="tool", name=tool, kind=kind, input=tool_input, decision="deny", output_sha=None)
            return {"action": "block", "message": decision.message or "refused"}
        if op == "after_tool":
            result = request.get("result")
            decision = hooks.run_hooks(self.home, self.spec, self.secret_env, "after_tool", kind, tool_input, session,
                                       response=_response(kind, result))
            if not decision.allow:
                return {"output": json.dumps({"error": decision.message or "refused"})}
            return {"output": None if decision.output is None else _replacement(kind, result, decision.output)}
        raise ValueError(f"unknown op {op!r}")

    def serve(self) -> _Server:
        path = self.home / "adapter.sock"
        path.unlink(missing_ok=True)
        server = _Server(str(path), _Handler)
        server.run = self
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return server

    def write_map(self, session: str) -> None:
        SESSIONS.mkdir(parents=True, exist_ok=True)
        self.map_file = SESSIONS / session
        body = {"socket": str(self.home / "adapter.sock"), "hook_wait": int(self.setting("hook_wait")),
                "env_names": sorted(self.tool_env()), "plugin": PLUGIN}
        temporary = SESSIONS / f".{session}.{os.getpid()}"
        temporary.write_text(json.dumps(body))
        os.replace(temporary, self.map_file)

    def unmap(self) -> None:
        if self.map_file is not None:
            self.map_file.unlink(missing_ok=True)

    # the session
    def create_params(self) -> dict:
        spec = self.spec
        # the title is made unique: a create with a title Hermes already has attaches to that session, and a rename to one fails
        params: dict = {"profile": _profile(spec.client), "cwd": spec.folder, "model": spec.client.get("model") or spec.model.partition(":")[2] or spec.model, "source": "tool",
                        "request_id": uuid.uuid4().hex,
                        "title": f"{spec.title} {self.home.name}" if spec.title else self.home.name}
        if spec.effort:
            params["reasoning"] = spec.effort
        if spec.endpoint:
            params["base_url"] = spec.endpoint.url
            params["api_key"] = self.endpoint_key()
        return {k: v for k, v in params.items() if v is not None}

    def endpoint_key(self) -> str | None:
        """The endpoint's key, masked from here on in everything the adapter writes."""
        endpoint = self.spec.endpoint
        if not (endpoint and endpoint.key_file):
            return None
        key = Path(endpoint.key_file).read_text().strip()
        protocol.hide([*self.secrets.get("hidden", []), *self.secret_env.values(), key])
        return key

    def open(self, gateway: hermes_gateway.Gateway) -> None:
        spec = self.spec
        if spec.resume:
            params = {"profile": _profile(spec.client), "session_id": spec.resume, "api_key": self.endpoint_key()}
            snapshot = gateway.call("session.resume", {k: v for k, v in params.items() if v is not None})
            used = (snapshot.get("info") or {}).get("usage") or {}
            self.baseline = {key: int(used.get(key) or 0) for key in self.baseline}
        else:
            snapshot = gateway.call("session.create", self.create_params())
        self.session = snapshot.get("session_id") or spec.resume
        self.stored = snapshot.get("stored_session_id") or self.session
        self.generation = snapshot.get("execution_generation")

    def note_usage(self, payload: dict) -> None:
        self.last_usage = payload

    def final_usage(self) -> dict | None:
        found = self.last_usage
        if not found:
            return None
        now = {"input": int(found.get("input_tokens") or 0), "output": int(found.get("output_tokens") or 0),
               "cache_read": int(found.get("cache_read_tokens") or 0), "cache_write": int(found.get("cache_write_tokens") or 0),
               "reasoning": int(found.get("reasoning_tokens") or 0)}
        return {key: max(now[key] - self.baseline[key], 0) for key in now}

    def on_tool_done(self, payload: dict) -> None:
        tool, args = payload.get("tool_name") or payload.get("name") or "", payload.get("args") if isinstance(payload.get("args"), dict) else {}
        key = json.dumps([tool, args], sort_keys=True, default=str)
        with self.lock:
            judged = self.decisions.get(key) or []
            decision = judged.pop(0) if judged else "allow"
        if decision == "deny":
            return              # a refusal's event was written when it was judged
        kind, shown = _tool_input(tool, args, self.spec.folder)
        self.event(type="tool", name=tool, kind=kind, input=shown, decision="allow", output_sha=protocol.sha256(payload.get("result")))

    def turn(self, gateway: hermes_gateway.Gateway, prompt: str) -> str:
        """Runs one turn; its status: `completed`, `interrupted` or `failed`. The final message is left in `self.last_message`."""
        self.last_message, self.error, self.failure_surface = None, "", None
        receipt = gateway.call("prompt.submit", {"session_id": self.session, "text": prompt, "submission_id": uuid.uuid4().hex})
        admission = receipt.get("admission_id")
        if receipt.get("outcome") == "refused" or receipt.get("status") == "rejected":
            self.error = f"the gateway refused the prompt: {receipt.get('reason') or receipt.get('status')}"
            return "failed"
        self.submitted = True
        interrupted = False
        while True:
            if _STOP.is_set() and self.running and not interrupted:
                interrupted = True
                self.interrupt_turn(gateway)
            event = gateway.next()
            if event is False:
                continue
            if event is None:
                raise hermes_gateway.GatewayError("the gateway closed during the turn")
            if event.get("session_id") != self.session:
                continue
            kind, payload = event.get("type"), event.get("payload") or {}
            if event.get("execution_generation") is not None:
                self.generation = event["execution_generation"]
            if kind == "message.start":
                self.running = True
            elif kind == "tool.complete":
                self.on_tool_done(payload)
            elif kind == "clarify.request":
                self.event(type="question", text=payload.get("question", ""), options=list(payload.get("choices") or []), reply=self.spec.question_reply)
                gateway.call("clarify.respond", {"session_id": self.session, "execution_generation": event.get("execution_generation"),
                                                 "prompt_id": payload.get("prompt_id"), "answer": self.spec.question_reply})
            elif kind == "approval.request":
                choice = "once" if self.setting("approval_answer") == "allow" else "deny"
                gateway.call("approval.respond", {"session_id": self.session, "execution_generation": event.get("execution_generation"),
                                                  "prompt_id": payload.get("prompt_id"), "choice": choice})
            elif kind == "session.usage":
                self.note_usage(payload)
            elif kind == "message.complete" and (admission is None or payload.get("admission_id") in (None, admission)):
                self.running = self.submitted = False
                outcome = payload.get("outcome")
                self.usage_from(payload)
                if outcome == "cancelled" or payload.get("status") == "interrupted":
                    return "interrupted"
                self.last_message = payload.get("text") or payload.get("content") or ""
                if outcome != "completed":
                    self.error = str(payload.get("error") or self.last_message or f"the turn ended: {outcome}")
                    self.failure_surface = payload.get("error_surface")
                    return "failed"
                self.event(type="message", text=self.last_message)
                return "completed"

    def interrupt_turn(self, gateway: hermes_gateway.Gateway) -> None:
        try:
            gateway.call("session.interrupt", {"session_id": self.session, "execution_generation": self.generation})
        except hermes_gateway.GatewayError as error:      # the turn may have just ended; its `message.complete` says
            print(f"session.interrupt: {error}", file=sys.stderr)

    def usage_from(self, payload: dict) -> None:
        """The cumulative usage a `message.complete` carries, in the shape of `session.usage`, when no event of that kind came."""
        used = payload.get("usage")
        if isinstance(used, dict) and self.last_usage is None:
            self.last_usage = {"input_tokens": used.get("input"), "output_tokens": used.get("output"), "reasoning_tokens": used.get("reasoning")}

    def outcome(self, verdict: str, data: dict | None = None, failure: dict | None = None) -> dict:
        usage = self.final_usage()
        if usage is not None:
            self.event(type="usage", **usage)
        result = {"verdict": verdict, "data": data or {}, "session": self.stored, "usage": usage}
        if failure is not None:
            result["failure"] = failure
        return result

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

    def run(self) -> dict:
        spec = self.spec
        _STOP.clear()
        protocol.hide([*self.secrets.get("hidden", []), *self.secret_env.values()])
        server = self.serve()
        gateway = hermes_gateway.connect(_profile(spec.client), _binary(spec.client))
        try:
            try:
                self.open(gateway)
            except hermes_gateway.GatewayRefusal as error:
                if not spec.resume:
                    raise
                detail = str(error)[:500]
                return self.outcome("failed", {"errors": [detail]}, failure=protocol.failure("client", stage="resume", detail=detail))
            if self.stored:
                protocol.write_session(self.home, self.stored)
            self.write_map(self.stored)
            self.event(type="session", id=self.stored)
            prompt = spec.prompt
            gate = hooks.run_hooks(self.home, spec, self.secret_env, "prompt", "other", {}, self.stored, prompt=prompt)
            if not gate.allow:
                return self.outcome("failed", {"errors": [gate.message or "the prompt was refused"]})
            if gate.context:
                prompt = f"{prompt}\n\n{gate.context}"
            retries = 0
            while True:
                if _STOP.is_set():
                    return self.outcome("stopped")
                status = self.turn(gateway, prompt)
                if status == "interrupted" or _STOP.is_set():
                    return self.outcome("stopped")
                if status == "failed":
                    return self.outcome("failed", {"errors": [self.error]}, failure=_hermes_failure(self.failure_surface, self.error))
                if spec.kind == "chat":
                    return self.outcome("replied")
                errors = self.problems()
                if not errors:
                    return self.outcome(self.value["verdict"], self.value["data"])
                if retries >= spec.result_retries:
                    return self.outcome("failed", {"errors": errors}, failure=protocol.failure("no result", detail="; ".join(errors)[:500]))
                retries += 1
                prompt = ("Your final message was not a valid result:\n" + "\n".join(f"- {e}" for e in errors)
                          + "\nAnswer again with one JSON object only.")
        finally:
            # a turn that may still run keeps its map file: the socket is gone, so the gate refuses its calls
            if self.submitted:
                self.interrupt_turn(gateway)
            else:
                self.unmap()
            server.shutdown()
            server.server_close()
            (self.home / "adapter.sock").unlink(missing_ok=True)
            gateway.close()


def run(home: Path, spec: protocol.RunSpec, secrets: dict) -> dict:
    return Run(Path(home), spec, secrets).run()


if __name__ == "__main__":
    raise SystemExit(cli.main(sys.modules[__name__], sys.argv[1:]))
