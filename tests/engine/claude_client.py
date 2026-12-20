"""A fake `claude` for the engine tests: the recording tests/agents/data/claude_<case>.jsonl replayed by tests/agents/fake_claude.py.

`install(tmp_path, monkeypatch)` returns the machine settings that point `agents.claude.client.binary` at it; the recording's result
(`RECORDED`) can be replaced by `result`. `-p /usage` (the adapter's `describe`) answers with the recorded describe answer."""
import json
import sys
from pathlib import Path

AGENTS = Path(__file__).resolve().parent.parent / "agents"
RECORDED = {"verdict": "done", "data": {"summary": "s"}}
SESSION = "e322d6bd-23eb-41f0-aec9-df77d466d41b"          # the session id of the recording


def replaced(value, old, new):
    if value == old:
        return new
    if isinstance(value, dict):
        return {key: replaced(item, old, new) for key, item in value.items()}
    if isinstance(value, list):
        return [replaced(item, old, new) for item in value]
    return value


def install(tmp_path, monkeypatch, result=None, case="structured") -> str:
    lines = [json.loads(text) for text in (AGENTS / "data" / f"claude_{case}.jsonl").read_text().splitlines()]
    if result is not None:
        lines = replaced(lines, RECORDED, result)
    script = tmp_path / "claude-script.jsonl"
    script.write_text("".join(json.dumps(line) + "\n" for line in lines))
    binary = tmp_path / "bin" / "claude"
    binary.parent.mkdir(exist_ok=True)
    binary.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{AGENTS / "fake_claude.py"}" "$@"\n')
    binary.chmod(0o755)
    monkeypatch.setenv("FAKE_CLAUDE_SCRIPT", str(script))
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(tmp_path / "claude.log"))
    return f"[agents.claude.client]\nbinary = {json.dumps(str(binary))}\n"


def log(tmp_path) -> list[dict]:
    """What the fake saw: its argv line first (`argv`, `config_dir`, `cwd`, `env`), then every message it received."""
    return [json.loads(line) for line in (tmp_path / "claude.log").read_text().splitlines()]
