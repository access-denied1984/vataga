"""A fake `codex app-server` for the engine tests: the recording tests/agents/data/codex_<case>.jsonl replayed by tests/agents/fake_app_server.py.

`install(tmp_path, monkeypatch)` returns the machine settings that point `agents.codex.client.binary` at it. The recording's result
(`RECORDED`) can be replaced by `result`. `log(tmp_path)` is what the fake saw: its argv line, then every message it received."""
import json
import sys
from pathlib import Path

AGENTS = Path(__file__).resolve().parent.parent / "agents"
RECORDED = {"verdict": "done", "data": {"summary": "all done"}}
SESSION = "01a299e4-39f1-7610-ae41-22ea6dd78de0"          # the thread id of the recording


def install(tmp_path, monkeypatch, result=None, case="final") -> str:
    text = (AGENTS / "data" / f"codex_{case}.jsonl").read_text()
    if result is not None:
        text = text.replace(json.dumps(json.dumps(RECORDED))[1:-1], json.dumps(json.dumps(result))[1:-1])
    script = tmp_path / "codex-script.jsonl"
    script.write_text(text)
    binary = tmp_path / "bin" / "codex"
    binary.parent.mkdir(exist_ok=True)
    binary.write_text(f'#!/bin/sh\nFAKE_CASE="{script}" FAKE_LOG="{tmp_path / "codex.log"}" exec "{sys.executable}" "{AGENTS / "fake_app_server.py"}" "$@"\n')
    binary.chmod(0o755)         # its own variables: the hermes stand-in of the tests reads FAKE_LOG too
    return f"[agents.codex.client]\nbinary = {json.dumps(str(binary))}\n"


def log(tmp_path) -> list[dict]:
    return [json.loads(line) for line in (tmp_path / "codex.log").read_text().splitlines()]
