"""The kind registry, the runtime port, the `external` runtime and the provider defaults (providers.py, runtimes/, settings.py)."""
import json
import multiprocessing
import os
import time
from datetime import datetime, timedelta, timezone

import pytest

from vataga import shipped
from vataga.accounts import endpoint
from vataga.accounts.usage import Window, Windows
from vataga.engine import providers, runtimes, settings
from vataga.engine.runtimes.external import External

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)
URL = "http://127.0.0.1:1/v1"
LOCAL = f'[providers.laptop]\nkind = "local"\nurl = "{URL}"\ntimeout = 5\n[roles.worker]\nmodels = ["laptop:q", "codex:terra"]\n'
TIERS = '\n[model_tiers]\nq = "local"\n'


def load(tmp_path, text="", repository=None):
    return settings.load(repository, tmp_path / "machine.toml", text + (TIERS if "[model_tiers]" not in text else ""), shipped=shipped.DIR)


def readers(**by_client):
    return {client: (reading if callable(reading) else (lambda *a, _r=reading, **k: _r)) for client, reading in by_client.items()}


def zero():
    return Windows(Window(0, NOW + timedelta(hours=2)), Window(0, NOW + timedelta(hours=48)))


def test_kinds_registry_same_verdicts(tmp_path):
    assert set(providers.KINDS) == {"subscription", "local", "api_key"}
    loaded = load(tmp_path, LOCAL.split("[roles")[0] + '[providers.router]\nkind = "api_key"\nbudget = 10\nspent = 10\n[roles.worker]\nmodels = ["claude:sonnet", "laptop:q", "router:q"]\n')
    found = providers.status("worker", loaded, NOW, readers(claude=zero(), local=endpoint.Reading(False, "refused")))
    assert [(v.model, v.open, v.reason) for v in found] == [("claude:sonnet", True, found[0].reason), ("laptop:q", False, "refused"),
                                                          ("router:q", False, "spend 10 reached the budget 10")]
    assert providers._verdict("x:y", loaded, "x", "odd", NOW, None) == providers.Verdict("x:y", False, "unknown kind 'odd'")


def test_external_still_writes_local_checks(tmp_path):
    loaded = load(tmp_path, LOCAL)
    state = tmp_path / "state"
    pick = providers.choose("worker", loaded, NOW, readers(local=endpoint.Reading(True, "ok"), codex=zero()), state=state)
    assert pick.model == "laptop:q"
    assert json.loads((state / "local_checks.json").read_text())["laptop"]["url"] == URL
    stored = providers.stored_readings(state, NOW, loaded)
    assert stored("laptop", "local", type("P", (), {"check_url": URL})()) == endpoint.Reading(True, "ok")


def test_unknown_runtime_refused(tmp_path):
    with pytest.raises(settings.SettingsError) as error:
        load(tmp_path, LOCAL.replace("timeout = 5", 'runtime = "nope"'))
    assert "providers.laptop.runtime" in str(error.value)


def test_external_needs_url(tmp_path):
    with pytest.raises(settings.SettingsError) as error:
        load(tmp_path, '[providers.laptop]\nkind = "local"\n')
    assert "providers.laptop" in str(error.value) and "url" in str(error.value) and "external" in str(error.value)


def test_window_written_refused_for_external(tmp_path):
    with pytest.raises(settings.SettingsError) as error:
        load(tmp_path, LOCAL.replace("timeout = 5", "window = 4096"))
    assert "providers.laptop.window" in str(error.value) and "external" in str(error.value)


def test_external_with_shipped_defaults_loads(tmp_path):
    loaded = load(tmp_path, LOCAL)
    assert runtimes.of(loaded, "laptop").name == "external"
    assert loaded.provider_value("laptop", "idle_unload") == 900 and loaded.provider_value("laptop", "slots") == 1


def test_hermes_with_shipped_defaults_loads(tmp_path, monkeypatch):
    class Hermes(External):
        name = "hermes"
        can = frozenset({"idle_unload"})
        needs = ()
    monkeypatch.setitem(runtimes.RUNTIMES, "hermes", Hermes())
    loaded = load(tmp_path, '[providers.h]\nkind = "local"\nruntime = "hermes"\n')
    assert runtimes.of(loaded, "h").name == "hermes"
    with pytest.raises(settings.SettingsError, match="900"):
        load(tmp_path, '[providers.h]\nkind = "local"\nruntime = "hermes"\nidle_unload = 60\n')
    load(tmp_path, '[providers.h]\nkind = "local"\nruntime = "hermes"\nidle_unload = 900\n')


def test_provider_value_falls_back_to_defaults(tmp_path):
    loaded = load(tmp_path, LOCAL.replace("timeout = 5", "timeout = 5\ncheck_timeout = 2"))
    assert loaded.provider_value("laptop", "check_timeout") == 2
    assert loaded.provider_value("laptop", "start_timeout") == 300
    assert loaded.provider_value("laptop", "no_such_key") is None


def test_runner_machine_file_sets_provider_defaults(tmp_path):
    loaded = settings.load(None, tmp_path / "machine.toml", '[hub]\nurl = "https://alpha"\n[provider_defaults]\nidle_unload = 60\n', shipped=shipped.DIR)
    assert loaded.value("provider_defaults.idle_unload") == 60


def test_state_read_missing_is_stopped(tmp_path):
    found = runtimes.read(tmp_path, "laptop")
    assert found["state"] == "stopped" and found["starting"] == {} and found["using"] == {} and found["url"] is None
    (tmp_path / "runtimes").mkdir()
    (tmp_path / "runtimes" / "laptop.json").write_text("{not json")
    assert runtimes.read(tmp_path, "laptop")["state"] == "stopped"


def test_state_update_drops_stale_starting(tmp_path):
    loaded = load(tmp_path, LOCAL)
    old = (NOW - timedelta(seconds=301)).isoformat()
    fresh = (NOW - timedelta(seconds=10)).isoformat()

    def put(found):
        found["starting"] = {"old": {"since": old}, "fresh": {"since": fresh}}
        found["using"] = {"dead": {"since": fresh, "pid": 2 ** 22 + 12345}, "me": {"since": fresh, "pid": os.getpid()}}
        return found
    runtimes.update(tmp_path, "laptop", put)
    after = runtimes.update(tmp_path, "laptop", lambda found: found, loaded, NOW)
    assert list(after["starting"]) == ["fresh"] and list(after["using"]) == ["me"]
    assert runtimes.read(tmp_path, "laptop") == after


def _hold(state, started, release):
    with runtimes.locked(state, "laptop"):
        started.set()
        release.wait(10)


def test_locked_is_exclusive_across_processes(tmp_path):
    context = multiprocessing.get_context("fork")
    started, release = context.Event(), context.Event()
    process = context.Process(target=_hold, args=(tmp_path, started, release))
    process.start()
    try:
        assert started.wait(10)
        waited = context.Event()

        def contender():
            with runtimes.locked(tmp_path, "laptop"):
                waited.set()
        other = context.Process(target=contender)
        other.start()
        time.sleep(0.3)
        assert not waited.is_set()
        release.set()
        other.join(10)
        assert waited.is_set() and other.exitcode == 0
    finally:
        release.set()
        process.join(10)
