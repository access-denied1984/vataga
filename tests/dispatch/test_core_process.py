"""The core's process: its lock, its unit and its command (`docs/adr/0015-work-is-pulled-under-a-lease.md`, Contract)."""
from pathlib import Path

import pytest

from vataga import cli
from vataga.dispatch.adapters import serve
from vataga.engine import daemon


def test_a_second_core_of_one_state_is_refused(tmp_path):
    with serve.serving(tmp_path):
        with pytest.raises(serve.AlreadyRunning):
            with serve.serving(tmp_path):
                pass
    with serve.serving(tmp_path):      # the lock is free again
        pass


def test_the_unit_of_the_core_runs_its_command_and_keeps_its_runs_across_a_restart():
    text = daemon.core_unit_text(Path("/home/x/machine.toml"), python="/usr/bin/python3", path="/usr/bin", clone=Path("/c"))
    assert "-m vataga --config /home/x/machine.toml engine core" in text
    for line in ("KillMode=process", "Restart=on-failure", "RestartForceExitStatus=75", "OOMPolicy=continue", "TimeoutStopSec=90"):
        assert line in text.splitlines()


def test_install_writes_the_unit_of_the_core_beside_the_daemons(tmp_path, monkeypatch):
    machine = tmp_path / "machine.toml"
    machine.write_text("")
    file = daemon.install(machine, tmp_path / "units")
    assert file.name == "vataga-engine.service"
    assert (tmp_path / "units" / "vataga-core.service").is_file()


def test_the_core_command_exits_3_when_a_core_holds_the_lock(tmp_path, monkeypatch, capsys):
    def refuse(machine_file, log=print):
        raise serve.AlreadyRunning("engine: a core is already running (lock x)")
    monkeypatch.setattr(serve, "run_core", refuse)
    assert cli.main(["--config", str(tmp_path / "machine.toml"), "engine", "core"]) == serve.LOCK_HELD
    assert "already running" in capsys.readouterr().err
