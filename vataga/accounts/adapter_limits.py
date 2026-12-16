"""A pool's limit windows, read through the client's adapter (`agents.<client>.program limits <client-json>`, C3): no text is parsed here.

Claude: `session` is the five-hour window, `weekly_all` the weekly one. Codex: `primary` and `secondary`, with the account's credits state.
"""
import json
import os
import subprocess
from datetime import datetime, timezone
from typing import Callable

from .usage import Credits, UsageError, Window, Windows

FIVE_HOUR = {"claude": "session", "codex": "primary"}
WEEK = {"claude": "weekly_all", "codex": "secondary"}


def _moment(value):
    if not value:
        return None
    when = datetime.fromisoformat(str(value))
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def windows_of(client: str, answer) -> Windows:
    """The `Windows` of an adapter's `limits` answer; an answer without the two windows of the client is an error."""
    if not isinstance(answer, dict) or not isinstance(answer.get("windows"), list):
        raise UsageError(f"{client} limits printed no windows")
    found = {}
    for raw in answer["windows"]:
        if isinstance(raw, dict) and isinstance(raw.get("percent"), (int, float)) and raw.get("kind") not in found:
            found[raw["kind"]] = Window(int(raw["percent"]), _moment(raw.get("resets_at")))
    five, week = found.get(FIVE_HOUR[client]), found.get(WEEK[client])
    if five is None or week is None:
        raise UsageError(f"{client} limits lacks the {FIVE_HOUR[client]} or {WEEK[client]} window")
    credits = answer.get("credits")
    if not isinstance(credits, dict):
        return Windows(five, week)
    try:
        return Windows(five, week, credits=Credits(**credits))
    except TypeError as error:
        raise UsageError(f"{client} limits printed unreadable credits: {error}") from error


def adapter_reading(client: str) -> Callable[[object, str, str, str | None], Windows]:
    """`read(loaded, provider, model, config_dir)`: the windows of `provider`'s account through the adapter of `client`.

    `model` is any model of the provider (the client table is the adapter's, with the provider's words laid over it)."""
    def read(loaded, provider, model, config_dir=None):
        from ..engine import adapter_agent, agents
        words = agents.client_of(loaded, model)
        if config_dir and not words.get("config_dir"):
            words["config_dir"] = os.path.expanduser(config_dir)
        command = [*adapter_agent.program_of(loaded, client), "limits", json.dumps(words)]
        env = {**os.environ, "PYTHONPATH": adapter_agent.pythonpath()}
        try:
            done = subprocess.run(command, env=env, capture_output=True, text=True, errors="replace", stdin=subprocess.DEVNULL,
                                  timeout=loaded.value("agents.limits_timeout", 60))
        except (OSError, subprocess.TimeoutExpired) as error:
            raise UsageError(f"{client} limits: {error}") from error
        if done.returncode:
            raise UsageError(done.stderr.strip() or f"{client} limits exited {done.returncode}")
        try:
            answer = json.loads(done.stdout)
        except ValueError as error:
            raise UsageError(f"{client} limits printed no JSON") from error
        return windows_of(client, answer)
    return read
