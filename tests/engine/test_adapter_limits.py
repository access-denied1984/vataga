"""Limits read through the adapters (`accounts/adapter_limits.py`): the shipped programs against stand-in clients, no text parsed."""
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from vataga import shipped
from vataga.accounts import adapter_limits, governor
from vataga.accounts.usage import Credits, UsageError, Window, Windows
from vataga.engine import providers, settings

HERE = Path(__file__).parent.parent / "agents"
DATA = HERE / "data"
NOW = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)


def wrapper(tmp_path, name, fake):
    binary = tmp_path / name
    binary.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{HERE / fake}" "$@"\n')
    binary.chmod(0o755)
    return binary


def loaded_with(tmp_path, claude=None, codex=None):
    body = '[providers.claude]\nconfig_dir = "~/.claude-pool"\n'
    for name, binary in (("claude", claude), ("codex", codex)):
        if binary:
            body += f'[agents.{name}.client]\nbinary = "{binary}"\n'
    (tmp_path / "engine.toml").write_text(body + '\n[model_tiers]\nm = "standard"\n')
    return settings.load(None, tmp_path / "machine.toml", shipped=shipped.DIR)


def claude_reader(tmp_path, monkeypatch, recording):
    monkeypatch.setenv("FAKE_CLAUDE_SCRIPT", str(DATA / "claude_structured.jsonl"))
    monkeypatch.setenv("FAKE_CLAUDE_USAGE", str(recording))
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(tmp_path / "claude.log"))
    loaded = loaded_with(tmp_path, claude=wrapper(tmp_path, "claude", "fake_claude.py"))
    return lambda: adapter_limits.adapter_reading("claude")(loaded, "claude", "claude:", "~/.claude-pool")


def test_claude_limits_from_usage_report(tmp_path, monkeypatch):
    found = claude_reader(tmp_path, monkeypatch, DATA / "claude_usage_subscription.jsonl")()
    assert found == Windows(Window(42, datetime(2026, 12, 16, 18, 0, tzinfo=timezone.utc)),
                            Window(17, datetime.fromtimestamp(1797000000, timezone.utc)))
    call = json.loads((tmp_path / "claude.log").read_text().splitlines()[0])
    assert call["argv"] == ["-p", "/usage", "--output-format", "stream-json", "--verbose"]
    assert call["config_dir"] == str(Path("~/.claude-pool").expanduser())


def test_claude_no_report_closes_pool(tmp_path, monkeypatch):
    read = claude_reader(tmp_path, monkeypatch, DATA / "claude_usage_api_key.jsonl")
    with pytest.raises(UsageError, match="not on the subscription"):
        read()
    loaded = loaded_with(tmp_path, claude=wrapper(tmp_path, "claude", "fake_claude.py"))
    verdict = providers.provider_status(loaded, "claude", NOW, readers={"claude": lambda *a: read()})
    assert not verdict.open and "not on the subscription" in verdict.reason


def test_claude_turn_refused(tmp_path, monkeypatch):
    lines = [json.loads(l) for l in (DATA / "claude_usage_subscription.jsonl").read_text().splitlines()]
    for line in lines:
        if line.get("msg", {}).get("type") == "result":
            line["msg"]["num_turns"] = 1
    path = tmp_path / "turn.jsonl"
    path.write_text("\n".join(json.dumps(l) for l in lines))
    with pytest.raises(UsageError, match="the reading ran a model turn"):
        claude_reader(tmp_path, monkeypatch, path)()


def codex_case(tmp_path, monkeypatch, answer):
    entries = [json.loads(l) for l in (DATA / "codex_limits.jsonl").read_text().splitlines()]
    entries[-1] = ["server", {"id": 2, "result": answer}]
    (tmp_path / "case.jsonl").write_text("\n".join(json.dumps(e) for e in entries))
    monkeypatch.setenv("FAKE_CASE", str(tmp_path / "case.jsonl"))
    monkeypatch.setenv("FAKE_LOG", str(tmp_path / "codex.log"))
    loaded = loaded_with(tmp_path, codex=wrapper(tmp_path, "codex", "fake_app_server.py"))
    return adapter_limits.adapter_reading("codex")(loaded, "codex", "codex:terra", None)


def test_codex_limits_and_credits(tmp_path, monkeypatch):
    found = codex_case(tmp_path, monkeypatch, {"ordinaryUsageAllowed": False, "rateLimits": {
        "primary": {"usedPercent": 41, "resetsAt": 1800000000}, "secondary": {"usedPercent": 7, "resetsAt": 1800500000},
        "credits": {"hasCredits": True}, "rateLimitReachedType": "primary", "spendControlReached": False}})
    assert found == Windows(Window(41, datetime.fromtimestamp(1800000000, timezone.utc)), Window(7, datetime.fromtimestamp(1800500000, timezone.utc)))
    assert found.credits == Credits(ordinary_allowed=False, reached_type="primary", spend_control_reached=False, has_credits=True)
    assert found.credits.out_of_plan


def test_codex_refusal_is_the_reason(tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_CASE", str(DATA / "codex_limits.jsonl"))
    monkeypatch.setenv("FAKE_LOG", str(tmp_path / "codex.log"))
    loaded = loaded_with(tmp_path, codex=wrapper(tmp_path, "codex", "fake_app_server.py"))
    with pytest.raises(UsageError, match="authentication required"):
        adapter_limits.adapter_reading("codex")(loaded, "codex", "codex:terra", None)


def test_governor_windows_mapped():
    claude = adapter_limits.windows_of("claude", {"windows": [
        {"kind": "weekly_scoped", "percent": 99, "resets_at": None}, {"kind": "weekly_all", "percent": 30, "resets_at": "2026-12-20T00:00:00+00:00"},
        {"kind": "session", "percent": 12, "resets_at": "2026-12-16T15:00:00+00:00"}], "credits": None})
    assert claude == (Window(12, datetime(2026, 12, 16, 15, tzinfo=timezone.utc)), Window(30, datetime(2026, 12, 20, tzinfo=timezone.utc)))
    assert claude.credits is None
    codex = adapter_limits.windows_of("codex", {"windows": [{"kind": "secondary", "percent": 5, "resets_at": None},
                                                             {"kind": "primary", "percent": 6, "resets_at": None}], "credits": None})
    assert codex == (Window(6, None), Window(5, None))
    with pytest.raises(UsageError, match="lacks"):
        adapter_limits.windows_of("claude", {"windows": [{"kind": "session", "percent": 1, "resets_at": None}]})


def test_pool_verdict_unchanged_for_same_windows():
    limits = governor.Limits(five_hour_max=85, weekly_max=95, weekly_buffer=10)
    soon = NOW + timedelta(hours=2)
    for five, week in ((10, 10), (90, 10), (10, 99)):
        mapped = adapter_limits.windows_of("claude", {"windows": [
            {"kind": "session", "percent": five, "resets_at": soon.isoformat()},
            {"kind": "weekly_all", "percent": week, "resets_at": (NOW + timedelta(days=3)).isoformat()}]})
        direct = Windows(Window(five, soon), Window(week, NOW + timedelta(days=3)))
        assert governor.pool_verdict(mapped, NOW, limits) == governor.pool_verdict(direct, NOW, limits)


def test_shipped_readers_go_through_adapters():
    assert providers.READERS["claude"].__qualname__.startswith("adapter_reading") and providers.READERS["codex"].__qualname__.startswith("adapter_reading")
