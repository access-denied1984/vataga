"""The command gate of a vataga run in Hermes (C6): the hooks ask the run's adapter, over its socket, about every tool call.

A session is vataga's when `<SESSIONS>/<session_id>` exists; every other session (the owner's own chat) is left alone. The file
is `{"socket", "hook_wait", "env_names", "plugin"}`; the adapter writes it before the run's first turn and removes it at the end.
Standard library only: the gateway imports this file by path, in its own environment.
"""
import json
import os
import re
import socket
import time
from pathlib import Path

PLUGIN = 1
# the same root as `processes.STATE`'s parent, never an environment variable: the gateway's environment is not the adapter's
SESSIONS = Path.home() / ".local" / "state" / "vataga" / "hermes-sessions"
FAILED = "blocked: hook failed"
SAFE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
LINE_MAX = 16 * 1024 * 1024


def entry(session_id):
    """The map file's content for a session, or None when the session is not vataga's."""
    if not isinstance(session_id, str) or not SAFE_ID.fullmatch(session_id):
        return None
    try:
        found = json.loads((SESSIONS / session_id).read_text())
    except (OSError, ValueError):
        return None
    return found if isinstance(found, dict) else None


def ask(found, request):
    """One request on the adapter's socket, one JSON line back; every failure raises."""
    deadline = time.monotonic() + float(found["hook_wait"])
    with socket.socket(socket.AF_UNIX) as conn:
        conn.settimeout(max(deadline - time.monotonic(), 0.001))
        conn.connect(found["socket"])
        conn.sendall(json.dumps(request).encode() + b"\n")
        data = b""
        while b"\n" not in data:
            conn.settimeout(max(deadline - time.monotonic(), 0.001))
            if time.monotonic() >= deadline:
                raise TimeoutError("no answer in time")
            chunk = conn.recv(65536)
            if not chunk or len(data) > LINE_MAX:
                raise OSError("the adapter closed the connection")
            data += chunk
    answer = json.loads(data.split(b"\n", 1)[0])
    if not isinstance(answer, dict):
        raise ValueError("the answer is not an object")
    return answer


class Gate:
    def __init__(self, ctx):
        self.ctx = ctx
        self.releases = {}             # session id -> the release of its session env registration

    def mine(self, session_id):
        """The map file of a vataga session; releases the session env of one whose file is gone."""
        found = entry(session_id)
        if found is None and (release := self.releases.pop(session_id, None)) is not None:
            try:
                release.dispose()
            except Exception:
                pass
        return found

    def watch_env(self, session_id, found):
        """Register the session's tool environment the first time the session is seen."""
        names = found.get("env_names")
        if session_id in self.releases or not names or not isinstance(names, list):
            return

        def resolver(asked):
            if asked != session_id or (now := entry(session_id)) is None:
                return {}
            try:
                env = ask(now, {"op": "env", "session_id": session_id}).get("env")
            except Exception:
                return {}
            return {k: v for k, v in env.items() if isinstance(k, str) and isinstance(v, str)} if isinstance(env, dict) else {}
        try:
            self.releases[session_id] = self.ctx.register_session_env(names, resolver)
        except Exception:
            pass                       # a refused name leaves the command without the variable; the gate still judges it

    def pre_tool_call(self, tool_name=None, args=None, session_id=None, **_):
        found = self.mine(session_id)
        if found is None:
            return None
        try:
            self.watch_env(session_id, found)
            answer = ask(found, {"op": "before_tool", "session_id": session_id, "tool": tool_name, "args": args})
            if answer.get("action") == "allow":
                return None
            if answer.get("action") == "block" and isinstance(answer.get("message"), str):
                return {"action": "block", "message": answer["message"]}
            raise ValueError("the answer is neither allow nor block")
        except Exception as error:
            return {"action": "block", "message": f"vataga gate: the call is refused ({type(error).__name__})"}

    def transform_tool_result(self, tool_name=None, args=None, result=None, session_id=None, **_):
        found = self.mine(session_id)
        if found is None:
            return None
        try:
            output = ask(found, {"op": "after_tool", "session_id": session_id, "tool": tool_name, "args": args,
                                 "result": result}).get("output")
            if output is None or isinstance(output, str):
                return output
            raise ValueError("the output is not text")
        except Exception:
            return FAILED

    def subagent_start(self, parent_session_id=None, child_session_id=None, **_):
        """A child of a vataga session is vataga's: it gets the parent's map file."""
        found = self.mine(parent_session_id)
        if found is None or not isinstance(child_session_id, str) or not SAFE_ID.fullmatch(child_session_id):
            return None
        target = SESSIONS / child_session_id
        temp = target.with_name(f".{child_session_id}.{os.getpid()}")
        temp.write_text(json.dumps(found))
        os.replace(temp, target)
        self.watch_env(child_session_id, found)
        return None


def register(ctx):
    gate = Gate(ctx)
    ctx.register_hook("pre_tool_call", gate.pre_tool_call)
    ctx.register_hook("transform_tool_result", gate.transform_tool_result)
    ctx.register_hook("subagent_start", gate.subagent_start)
