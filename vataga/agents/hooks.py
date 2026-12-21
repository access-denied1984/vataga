"""The hooks of a repository, run on the adapter's side at a tool event (C5): one function every adapter calls; it runs the
`RunSpec.hooks` entries and turns their answers into allow or deny. Any failure refuses the call.
"""
import json
import os
import shlex
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import vataga

from .protocol import RunSpec

CLAUDE_NAMES = {"shell": "Bash", "read": "Read", "edit": "Edit"}
EVENT_NAMES = {"before_tool": "PreToolUse", "after_tool": "PostToolUse", "prompt": "UserPromptSubmit"}
TAIL = 300


@dataclass(frozen=True)
class Decision:
    allow: bool
    message: str | None = None
    output: object | None = None
    context: str | None = None


def _argv(words: list[str]) -> list[str]:
    return [sys.executable, "-P", "-m", "vataga", "hook", *words]


def _failed(name: str, tail: str) -> Decision:
    return Decision(False, f"hook {name} failed: {tail.strip()[-TAIL:]}")


def _answer(name: str, done: subprocess.CompletedProcess):
    """`("deny", message)`, `("ok", {"output"?, "context"?})` or `("fail", tail)` for one finished hook."""
    if done.returncode == 2:
        return "deny", done.stderr.strip() or f"hook {name} denied the call"
    if done.returncode != 0:
        return "fail", done.stderr or done.stdout or f"exit {done.returncode}"
    text = done.stdout.strip()
    if not text:
        return "ok", {}
    try:
        value = json.loads(text)
    except ValueError:
        return "fail", f"unparsable answer: {text}"
    if not isinstance(value, dict):
        return "fail", f"unexpected answer: {text}"
    special = value.get("hookSpecificOutput")
    if special is not None and not isinstance(special, dict):
        return "fail", f"unexpected answer: {text}"
    special = special or {}
    if value.get("decision") == "block":
        return "deny", str(value.get("reason") or f"hook {name} denied the call")
    if special.get("permissionDecision") == "deny":
        return "deny", str(special.get("permissionDecisionReason") or special.get("reason") or f"hook {name} denied the call")
    found: dict = {}
    if "updatedToolOutput" in special:
        found["output"] = special["updatedToolOutput"]
    if isinstance(special.get("additionalContext"), str):
        found["context"] = special["additionalContext"]
    if found or special.get("permissionDecision") in ("allow", "ask") or value == {}:
        return "ok", found
    return "fail", f"unexpected answer: {text}"


def run_hooks(home: Path, spec: RunSpec, secret_env: dict[str, str], event: str, kind: str, tool_input: dict,
              session: str | None, response: object | None = None, prompt: str | None = None) -> Decision:
    env = {**os.environ, **spec.tool_env, **secret_env, "VATAGA_RUN_HOME": str(home),
           "PYTHONPATH": str(Path(vataga.__file__).resolve().parent.parent)}
    output, contexts = None, []
    for entry in sorted(spec.hooks, key=lambda e: e.name):
        if entry.event != event or entry.matcher not in ("", kind):
            continue
        payload = {"hook_event_name": EVENT_NAMES[event], "tool_name": CLAUDE_NAMES.get(kind, kind), "tool_input": tool_input,
                   "cwd": spec.folder, "session_id": session or ""}
        current = response if output is None else output
        if current is not None:
            payload["tool_response"] = current
        if prompt is not None:
            payload["prompt"] = prompt
        try:
            done = subprocess.run(_argv(shlex.split(entry.command)), input=json.dumps(payload), timeout=entry.timeout, env=env,
                                  capture_output=True, text=True)
            verdict, found = _answer(entry.name, done)
        except subprocess.TimeoutExpired:
            return _failed(entry.name, f"timed out after {entry.timeout}s")
        except Exception as error:      # a hook that cannot even start refuses the call
            return _failed(entry.name, f"{type(error).__name__}: {error}")
        if verdict == "deny":
            return Decision(False, found)
        if verdict == "fail":
            return _failed(entry.name, found)
        if "output" in found:
            output = found["output"]
        if "context" in found:
            contexts.append(found["context"])
    return Decision(True, output=output, context="\n".join(contexts) or None)
