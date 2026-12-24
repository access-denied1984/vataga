"""What an adapter program says about its client (`describe`, C3): asked once per `agents.describe_ttl` and kept in
`<state>/describe/<adapter>-<sha1(client-json)[:12]>.json`."""
import hashlib
import json
import os
import subprocess
from pathlib import Path

from . import adapter_agent, journal, processes, test_runs


def _cache(adapter: str, text: str) -> Path:
    return journal.state_root() / "describe" / f"{adapter}-{hashlib.sha1(text.encode()).hexdigest()[:12]}.json"


def forget(adapter: str, client: dict):
    """Drop the kept answer: the next `of` asks the program."""
    _cache(adapter, json.dumps(client, sort_keys=True)).unlink(missing_ok=True)


def of(loaded, adapter: str, client: dict, now) -> dict | str:
    """The `describe` answer of `adapter`'s program for `client`, or the reason text when the program failed (a failure is not kept)."""
    text = json.dumps(client, sort_keys=True)
    path = _cache(adapter, text)
    ttl = loaded.value("agents.describe_ttl", 3600)
    try:
        kept = json.loads(path.read_text())
        if now - kept["at"] < ttl:
            return kept["answer"]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    command = [*adapter_agent.program_of(loaded, adapter), "describe", text]
    env = {**test_runs.inherited(os.environ), "PYTHONPATH": adapter_agent.pythonpath()}
    try:
        done = subprocess.run(command, env=env, capture_output=True, text=True, errors="replace", stdin=subprocess.DEVNULL,
                              timeout=loaded.value("agents.describe_timeout", 30))
    except (OSError, subprocess.TimeoutExpired) as error:
        return f"{adapter} describe failed: {error}"
    if done.returncode:
        return done.stderr.strip() or f"{adapter} describe exited {done.returncode}"
    try:
        answer = json.loads(done.stdout)
    except ValueError:
        return f"{adapter} describe printed no JSON"
    if not isinstance(answer, dict) or answer.get("protocol") != 1 or not isinstance(answer.get("capabilities"), dict):
        return f"{adapter} describe answered another protocol or no capabilities"
    path.parent.mkdir(parents=True, exist_ok=True)
    processes.write_json(path, {"at": now, "answer": answer})
    return answer
