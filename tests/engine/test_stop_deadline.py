from pathlib import Path

from vataga import shipped
from vataga.engine import daemon, settings


def test_unit_uses_loaded_stop_wait(tmp_path):
    machine = tmp_path / 'machine.toml'
    loaded = settings.load(None, machine, machine_text='[daemon]\nstop_wait = 120\n', shipped=shipped.DIR)
    text = daemon.core_unit_text(Path('/machine.toml'), loaded, python='/usr/bin/python3', path='/usr/bin')
    assert 'TimeoutStopSec=150' in text
    assert 'OOMPolicy=continue' in text
    assert 'KillMode=process' in text
