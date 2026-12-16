"""The owner's pause: `providers.<p>.paused_until` closes a provider and unloads it when nothing uses it (C10, C5)."""
import json
import os
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from vataga import shipped
from vataga.engine import api, daemon, providers, runtimes, settings
from vataga.engine.fleet import runner

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)
FUTURE = (NOW + timedelta(hours=2)).isoformat()
PAST = (NOW - timedelta(hours=2)).isoformat()
BASE = ('[providers.laptop]\nkind = "local"\nagent = "hermes"\nruntime = "system"\nmodels = ["m"]\nmodel_path = "{model}"\nwindow = 5\n'
        '[roles.worker]\nmodels = ["laptop:m"]\n[model_tiers]\nm = "local"\n')


def load(tmp_path, paused=None):
    model = tmp_path / "x.gguf"
    model.write_text("weights")
    text = BASE.replace("{model}", str(model)).replace("window = 5\n", f'window = 5\n{f"paused_until = {json.dumps(paused)}" if paused else ""}\n')
    return settings.load(None, tmp_path / "machine.toml", text, shipped=shipped.DIR)


def verdict(loaded, state):
    return providers.provider_status(loaded, "laptop", NOW, state=state)


def test_pause_always_closes(tmp_path):
    found = verdict(load(tmp_path, "always"), tmp_path / "state")
    assert (found.open, found.reason) == (False, "paused by the owner")


def test_pause_until_future_closes_with_time(tmp_path):
    found = verdict(load(tmp_path, FUTURE), tmp_path / "state")
    assert (found.open, found.reason) == (False, f"paused by the owner until {FUTURE}")
    assert found.reopens == datetime.fromisoformat(FUTURE)


def test_expired_pause_loads_open(tmp_path, monkeypatch):
    monkeypatch.setattr(type(runtimes.RUNTIMES["system"]), "check",
                        lambda this, loaded, provider, state: runtimes.RuntimeState("stopped", None, None, NOW.isoformat()))
    loaded = load(tmp_path, PAST)
    assert providers.paused(loaded, "laptop", NOW) is None
    assert verdict(loaded, tmp_path / "state").open is True


def test_paused_values(tmp_path):
    assert providers.paused(load(tmp_path), "laptop", NOW) is None
    assert providers.paused(load(tmp_path, "always"), "laptop", NOW) == ""
    assert providers.paused(load(tmp_path, FUTURE), "laptop", NOW) == f"until {FUTURE}"


def test_a_value_that_is_not_always_or_a_time_with_offset_refused(tmp_path):
    for bad in ("tomorrow", "2026-12-04T12:00:00"):
        with pytest.raises(settings.SettingsError, match="providers.laptop.paused_until"):
            load(tmp_path, bad)


def test_check_pause_write():
    assert settings.check_pause_write({"providers.laptop.paused_until": PAST, "queue.parallel": 3}, NOW) == \
        f"providers.laptop.paused_until {PAST} is not in the future"
    assert settings.check_pause_write({"providers.laptop.paused_until": FUTURE}, NOW) is None
    assert settings.check_pause_write({"providers.laptop.paused_until": "always"}, NOW) is None
    assert settings.check_pause_write({"providers.laptop.paused_until": "soon"}, NOW) is None     # `load` says what is wrong with it
    assert settings.check_pause_write({"queue.parallel": 3}, NOW) is None


# ---- the write routes

class Daemon:
    def __init__(self, machine):
        self.machine_file, self.state, self.loaded = machine, machine.parent / "state", None
        self.reload()

    def reload(self, force=False):
        self.loaded = settings.load(None, self.machine_file, shipped=shipped.DIR)

    def engines(self):
        return {}


def served(tmp_path, monkeypatch):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    (tmp_path / "engine.toml").write_text(BASE.replace("{model}", "x.gguf"))
    daemon_ = Daemon(tmp_path / "machine.toml")
    return daemon_, SimpleNamespace(daemon=daemon_, loaded=daemon_.loaded, events=SimpleNamespace(append=lambda *a, **k: None))


def version(tmp_path):
    import hashlib
    return hashlib.sha256((tmp_path / "engine.toml").read_bytes()).hexdigest()


def test_write_past_time_refused_400(tmp_path, monkeypatch):
    _, server = served(tmp_path, monkeypatch)
    body = json.dumps({"version": version(tmp_path), "set": {"providers.laptop.paused_until": "2020-01-01T00:00:00+00:00"}}).encode()
    status, found = api.put_settings(server, {}, {":listener": api.LOCAL}, body)
    assert status == 400 and found["path"] == "providers.laptop.paused_until" and "providers.laptop.paused_until" in found["error"]
    assert "paused_until" not in (tmp_path / "engine.toml").read_text()


def test_write_future_time_accepted(tmp_path, monkeypatch):
    _, server = served(tmp_path, monkeypatch)
    until = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    body = json.dumps({"version": version(tmp_path), "set": {"providers.laptop.paused_until": until}}).encode()
    assert api.put_settings(server, {}, {":listener": api.LOCAL}, body)[0] == 200


def test_relay_write_past_refused(tmp_path, monkeypatch):
    daemon_, _ = served(tmp_path, monkeypatch)
    daemon_.event_log = SimpleNamespace(append=lambda *a, **k: None)
    status = runner.handle_settings_put(daemon_, {"version": version(tmp_path), "set": {"providers.laptop.paused_until": "2020-01-01T00:00:00+00:00"}})
    assert status[0] == "ok" and status[1]["status"] == 400
    assert "providers.laptop.paused_until" in status[1]["body"]["error"]
    assert "paused_until" not in (tmp_path / "engine.toml").read_text()


# ---- the unload

def ready(state, **over):
    runtimes.update(state, "laptop", lambda found: {**found, "state": "ready", "url": "http://127.0.0.1:9", "unit": "u",
                                                    "ready_at": NOW.isoformat(), "last_use": NOW.isoformat(), **over})


def tend(loaded, state, monkeypatch, running=0):
    calls = []
    monkeypatch.setattr(type(runtimes.RUNTIMES["system"]), "unload", lambda this, loaded, provider, root: (
        calls.append(provider), runtimes.update(root, provider, lambda found: {**found, "state": "stopped", "url": None, "starting": {}})))
    runtimes.tend(loaded, state, "laptop", NOW, 1, 2.0, lambda: running, lambda text: None)
    return calls


def test_paused_unloaded_when_idle(tmp_path, monkeypatch):
    state = tmp_path / "state"
    ready(state)          # last used just now: the idle clock alone would keep it
    assert tend(load(tmp_path, "always"), state, monkeypatch) == ["laptop"]
    assert runtimes.read(state, "laptop")["state"] == "stopped"


def test_unpaused_recent_not_unloaded(tmp_path, monkeypatch):
    state = tmp_path / "state"
    ready(state)
    assert tend(load(tmp_path), state, monkeypatch) == []


def test_expired_pause_not_unloaded(tmp_path, monkeypatch):
    state = tmp_path / "state"
    ready(state)
    assert tend(load(tmp_path, PAST), state, monkeypatch) == []


def test_paused_not_unloaded_while_running(tmp_path, monkeypatch):
    state = tmp_path / "state"
    ready(state)
    assert tend(load(tmp_path, "always"), state, monkeypatch, running=1) == []
    ready(state, using={"c": {"since": NOW.isoformat(), "pid": os.getpid()}})
    assert tend(load(tmp_path, "always"), state, monkeypatch) == []


def test_paused_not_unloaded_while_starting(tmp_path, monkeypatch):
    state = tmp_path / "state"
    ready(state, starting={"h": {"since": NOW.isoformat()}})
    assert tend(load(tmp_path, "always"), state, monkeypatch) == []


def test_pause_wins_over_failed_start(tmp_path):
    state = tmp_path / "state"
    runtimes.update(state, "laptop", lambda found: {**found, "attempt": {"at": NOW.isoformat(), "result": "failed", "reason": "boom", "seconds": 1.0}})
    found = verdict(load(tmp_path, "always"), state)
    assert (found.open, found.reason) == (False, "paused by the owner")
