"""Idle unload and the daemon's stop (runtimes/__init__.py `idle`, `unload_if`, `tend`, `stop_idle`; daemon `tend_models`, `stop_models`)."""
import os
import sys
import threading
from datetime import datetime, timedelta, timezone

from vataga import shipped
from tests.product.core_driver import CoreDriver
from vataga.engine import daemon, runtimes, settings
from tests.engine.test_daemon import settle

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)
OLD = (NOW - timedelta(seconds=901)).isoformat()
TEXT = ('[providers.box]\nkind = "local"\nagent = "hermes"\nruntime = "system"\nmodels = ["m"]\nmodel_path = "x.gguf"\nwindow = 5\n'
        '[roles.worker]\nmodels = ["box:m"]\n[model_tiers]\nm = "local"\n')


def load(tmp_path, text=TEXT):
    return settings.load(None, tmp_path / "machine.toml", text, shipped=shipped.DIR)


class Fake:
    """The runtime's `unload`, as `System.unload` ends: the state file says stopped."""

    def __init__(self, monkeypatch, state, hold=None):
        self.calls = []
        runtime = runtimes.RUNTIMES["system"]
        monkeypatch.setattr(type(runtime), "unload", lambda this, loaded, provider, root: self.unload(loaded, provider, root))
        self.state, self.hold = state, hold

    def unload(self, loaded, provider, root):
        self.calls.append(provider)
        runtimes.update(root, provider, lambda found: {**found, "state": "stopped", "url": None, "unit": None, "engine": None, "starting": {}})


def ready(state, **over):
    runtimes.update(state, "box", lambda found: {**found, "state": "ready", "url": "http://127.0.0.1:9", "unit": "u", "ready_at": OLD,
                                                   "last_use": OLD, **over})


def tend(loaded, state, running=0, now=NOW):
    logs = []
    runtimes.tend(loaded, state, "box", now, 1, 2.0, lambda: running, logs.append)
    return logs


def test_idle_after_idle_unload(tmp_path, monkeypatch):
    loaded, state = load(tmp_path), tmp_path / "state"
    fake = Fake(monkeypatch, state)
    ready(state)
    tend(loaded, state)
    assert fake.calls == ["box"] and runtimes.read(state, "box")["state"] == "stopped"


def test_not_idle_inside_idle_unload(tmp_path, monkeypatch):
    loaded, state = load(tmp_path), tmp_path / "state"
    fake = Fake(monkeypatch, state)
    ready(state, last_use=(NOW - timedelta(seconds=10)).isoformat())
    tend(loaded, state)
    assert fake.calls == []


def test_not_idle_while_starting(tmp_path, monkeypatch):
    loaded, state = load(tmp_path), tmp_path / "state"
    fake = Fake(monkeypatch, state)
    ready(state, starting={"h": {"since": NOW.isoformat()}})
    tend(loaded, state)
    assert fake.calls == []


def test_not_idle_while_running(tmp_path, monkeypatch):
    loaded, state = load(tmp_path), tmp_path / "state"
    fake = Fake(monkeypatch, state)
    ready(state)
    tend(loaded, state, running=1)
    assert fake.calls == []


def test_not_idle_while_a_chat_uses_it(tmp_path, monkeypatch):
    loaded, state = load(tmp_path), tmp_path / "state"
    fake = Fake(monkeypatch, state)
    ready(state, using={"c": {"since": NOW.isoformat(), "pid": os.getpid()}})
    tend(loaded, state)
    assert fake.calls == []


def test_idle_unload_zero_never(tmp_path, monkeypatch):
    loaded, state = load(tmp_path, TEXT.replace("window = 5", "window = 5\nidle_unload = 0")), tmp_path / "state"
    fake = Fake(monkeypatch, state)
    ready(state)
    tend(loaded, state)
    assert fake.calls == []


def test_reserve_racing_idle_unload(tmp_path, monkeypatch):
    """A `reserve` from another thread during the decision waits for the unload, then sees `stopped`."""
    loaded, state = load(tmp_path), tmp_path / "state"
    Fake(monkeypatch, state)
    ready(state)
    inside, seen = threading.Event(), {}

    def rule():
        inside.set()
        threading.Event().wait(0.3)         # the reserve below is already waiting on the lock
        return runtimes.idle(loaded, state, "box", NOW, 0)

    def reserve():
        inside.wait()
        seen["took"] = runtimes.reserve(loaded, state, "box", "h", 0)
        seen["state"] = runtimes.read(state, "box")["state"]

    thread = threading.Thread(target=reserve)
    thread.start()
    assert runtimes.unload_if(loaded, state, "box", rule)
    thread.join()
    assert seen == {"took": True, "state": "stopped"}


def test_clean_stop_unloads_idle_only(tmp_path, monkeypatch):
    loaded, state = load(tmp_path), tmp_path / "state"
    fake = Fake(monkeypatch, state)
    ready(state, last_use=NOW.isoformat(), ready_at=NOW.isoformat())      # recent: the clock does not matter at a stop
    runtimes.stop_idle(loaded, state, "box", lambda: 1, print)
    assert fake.calls == []
    runtimes.stop_idle(loaded, state, "box", lambda: 0, print)
    assert fake.calls == ["box"]


def test_restart_records_engine_and_keeps_clock(tmp_path, monkeypatch):
    loaded, state = load(tmp_path), tmp_path / "state"
    Fake(monkeypatch, state)
    ready(state, engine={"pid": 99, "started": 5.0}, last_use=(NOW - timedelta(seconds=10)).isoformat())
    before = runtimes.read(state, "box")
    tend(loaded, state)
    found = runtimes.read(state, "box")
    assert found["engine"] == {"pid": 1, "started": 2.0}
    assert (found["last_use"], found["ready_at"]) == (before["last_use"], before["ready_at"])


def test_tick_adopts_cli_started_unit(tmp_path, monkeypatch):
    (tmp_path / "machine.toml").write_text("")
    (tmp_path / "engine.toml").write_text(TEXT + '[repositories.demo]\nengine = "new"\ncore = "pull"\ntracker = "github:acme/demo"\n')
    state = tmp_path / "state"
    Fake(monkeypatch, state)
    ready(state, engine=None, last_use=NOW.isoformat(), ready_at=NOW.isoformat())
    found = CoreDriver(tmp_path / "machine.toml", state=state, connect=lambda loaded, name: None, clock=lambda: NOW.timestamp())
    found.tick()
    assert runtimes.read(state, "box")["engine"]["pid"] == os.getpid()


def test_used_sets_last_use(tmp_path):
    state = tmp_path / "state"
    runtimes.touch(state, "box", NOW)
    assert runtimes.read(state, "box")["last_use"] == NOW.isoformat()


def run_worker(tmp_path, monkeypatch, used):
    """One worker run on a provider made managed, its `used` replaced; returns the result entries of the worker."""
    from tests.engine import test_run
    monkeypatch.setattr(runtimes, "managed", lambda loaded, provider: sys._getframe(1).f_code.co_name == "record")     # the start path stays as it is
    monkeypatch.setattr(runtimes, "touch", used)
    world, agent, engine = test_run.build(tmp_path, test_run.SCRIPT)
    test_run.drive(engine, 6)
    return test_run.journal(tmp_path)


def test_record_sets_last_use_before_the_result_closes_the_run(tmp_path, monkeypatch):
    from tests.engine import test_run
    seen = []

    def used(state, provider, now_=None):
        seen.append((provider, [e for e in test_run.journal(tmp_path).read() if e.get("step") == "worker"]))

    journal = run_worker(tmp_path, monkeypatch, used)
    assert seen and seen[0][0] == "claude" and seen[0][1] == []         # no result yet: the run still counts as running
    assert [e for e in journal.read() if e.get("step") == "worker"]


def test_a_failed_last_use_does_not_lose_the_result(tmp_path, monkeypatch):
    def used(state, provider, now_=None):
        raise OSError("disk full")

    journal = run_worker(tmp_path, monkeypatch, used)
    assert [e for e in journal.read() if e.get("step") == "worker"]
