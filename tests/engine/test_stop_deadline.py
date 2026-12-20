from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace

from vataga.engine import daemon, settings
from vataga import shipped


def test_stop_wait_bounds_unfinished_steps():
    future = Future()
    instance = SimpleNamespace(busy={'one': future}, value=lambda key: 0)
    daemon.Daemon.wait_for_stop(instance)
    assert not future.done()


def test_unit_uses_loaded_stop_wait(tmp_path):
    machine = tmp_path / 'machine.toml'
    loaded = settings.load(None, machine, machine_text='[daemon]\nstop_wait = 120\n', shipped=shipped.DIR)
    text = daemon.unit_text(Path('/machine.toml'), loaded, python='/usr/bin/python3', path='/usr/bin')
    assert 'TimeoutStopSec=150' in text
    assert 'OOMPolicy=continue' in text
    assert 'KillMode=process' in text


def test_stopping_daemon_does_not_block_on_cleanup(monkeypatch, tmp_path):
    import threading
    from tests.product.update_world import UpdateWorld

    world = UpdateWorld(tmp_path, repositories=("alpha",))
    blocked = threading.Event()
    original_value = world.daemon.value
    monkeypatch.setattr(world.daemon, "stop_models", lambda: blocked.wait(5))
    monkeypatch.setattr(world.daemon, "value", lambda key: 0 if key == "daemon.stop_wait" else original_value(key))
    stopped = threading.Event()
    stopped.set()
    thread = threading.Thread(target=world.daemon.serve, args=(stopped,), daemon=True)
    thread.start()
    thread.join(1)
    blocked.set()
    assert not thread.is_alive()
