import threading
import time
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.product.update_world import UpdateWorld
from vataga import shipped
from vataga.engine import api, daemon, orphans, settings


def test_stop_wait_bounds_unfinished_steps():
    future = Future()
    instance = SimpleNamespace(busy={'one': future}, chatting={})
    daemon.Daemon.wait_for_stop(instance, 0)
    assert not future.done()


def test_unit_uses_loaded_stop_wait(tmp_path):
    machine = tmp_path / 'machine.toml'
    loaded = settings.load(None, machine, machine_text='[daemon]\nstop_wait = 120\n', shipped=shipped.DIR)
    text = daemon.unit_text(Path('/machine.toml'), loaded, python='/usr/bin/python3', path='/usr/bin')
    assert 'TimeoutStopSec=150' in text
    assert 'OOMPolicy=continue' in text
    assert 'KillMode=process' in text


@pytest.fixture
def served(monkeypatch, tmp_path):
    """A daemon to `serve` in a thread; `served.run(stop_wait)` answers the thread, `served.left` the codes `leave` was given."""
    world = UpdateWorld(tmp_path, repositories=("alpha",))
    found = world.daemon
    release = threading.Event()
    left = []
    original = found.value

    def run(stop_wait, told=True):
        monkeypatch.setattr(found, "value", lambda key: stop_wait if key == "daemon.stop_wait" else original(key))
        stop = threading.Event()
        if told:
            stop.set()
        thread = threading.Thread(target=found.serve, args=(stop,), daemon=True)
        thread.stop = stop
        thread.start()
        return thread

    monkeypatch.setattr(found, "leave", left.append)
    monkeypatch.setattr(api.Server, "start", lambda self: None)     # no real port in a test
    yield SimpleNamespace(daemon=found, run=run, release=release, left=left)
    release.set()
    world.stop()


@pytest.mark.parametrize("blocking", ["stop_models", "server"])
def test_cleanup_that_blocks_does_not_hold_a_stop(served, monkeypatch, blocking):
    if blocking == "server":
        monkeypatch.setattr(api.Server, "stop", lambda self: served.release.wait(10))
    else:
        monkeypatch.setattr(served.daemon, "stop_models", lambda: served.release.wait(10))
    thread = served.run(0)
    thread.join(2)
    assert not thread.is_alive()


def test_cleanup_that_blocks_does_not_hold_an_update(served, monkeypatch):
    monkeypatch.setattr(api.Server, "stop", lambda self: served.release.wait(10))
    served.daemon.exit_code = daemon.RESTART_CODE
    thread = served.run(0, told=False)
    thread.join(2)
    assert not thread.is_alive()


def test_a_pass_that_does_not_end_is_left_after_stop_wait(served, monkeypatch):
    ticking = threading.Event()
    monkeypatch.setattr(served.daemon, "tick", lambda: (ticking.set(), served.release.wait(10)))
    thread = served.run(1, told=False)
    assert ticking.wait(5)
    thread.stop.set()
    began = time.monotonic()
    while not served.left and time.monotonic() - began < 5:
        time.sleep(0.05)
    assert served.left == [0]


def test_the_pass_and_the_steps_share_one_deadline(served, monkeypatch):
    def tick():
        thread.stop.set()
        time.sleep(1.5)
        served.daemon.busy["one"] = Future()

    monkeypatch.setattr(served.daemon, "tick", tick)
    began = time.monotonic()
    thread = served.run(2, told=False)
    thread.join(10)
    assert not thread.is_alive() and time.monotonic() - began < 3.2


def test_a_clean_stop_still_unloads_idle_models_and_beats(served, monkeypatch):
    seen = []
    monkeypatch.setattr(served.daemon, "stop_models", lambda: seen.append("models"))
    monkeypatch.setattr(orphans, "beat", lambda *args: seen.append("beat"))
    monkeypatch.setattr(api.Server, "stop", lambda self: seen.append("server"))
    thread = served.run(5)
    thread.join(5)
    assert not thread.is_alive() and sorted(seen) == ["beat", "models", "server"]
    assert served.left == []
