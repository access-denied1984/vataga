"""What a release with a daemon loop left on the machine: its watcher and its unit."""
import subprocess
import sys

import pytest

from vataga.engine import daemon, orphans

HOLD = """
import fcntl, signal, sys, time
if sys.argv[2] == "deaf":
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
handle = open(sys.argv[1], "a")
fcntl.flock(handle, fcntl.LOCK_EX)
print("held", flush=True)
time.sleep(30)
"""


@pytest.fixture
def holder(tmp_path):
    started = []

    def start(manner="plain"):
        process = subprocess.Popen([sys.executable, "-c", HOLD, str(tmp_path / orphans.WATCHER), manner], stdout=subprocess.PIPE, text=True)
        started.append(process)
        assert process.stdout.readline() == "held\n"
        return process
    yield start
    for process in started:
        process.kill()
        process.wait()


@pytest.mark.parametrize("manner", ["plain", "deaf"])
def test_the_holder_of_the_watchers_lock_is_ended(tmp_path, holder, manner):
    process = holder(manner)
    orphans.end_watcher(tmp_path, wait=0.1)
    assert process.wait(timeout=5) < 0
    with orphans.held(tmp_path, orphans.WATCHER) as free:
        assert free


def test_with_no_watcher_nothing_is_done_and_nothing_made(tmp_path):
    orphans.end_watcher(tmp_path / "daemon")
    assert not (tmp_path / "daemon").exists()


def test_the_process_that_asks_is_never_ended(tmp_path):
    with orphans.held(tmp_path, orphans.WATCHER):
        orphans.end_watcher(tmp_path, wait=0.1)


@pytest.fixture
def machine(tmp_path):
    def write(core):
        (tmp_path / "machine.toml").write_text("")
        (tmp_path / "engine.toml").write_text(f'[repositories.alpha]\nengine = "new"\nbase = "main"\n{core}')
        units = tmp_path / "units"
        units.mkdir(exist_ok=True)
        (units / daemon.UNIT).write_text("old")
        return tmp_path / "machine.toml", units
    return write


def test_an_install_keeps_the_daemons_unit_while_a_repository_is_the_daemons(tmp_path, machine, monkeypatch):
    calls = []
    monkeypatch.setattr(daemon, "systemctl", lambda *args: calls.append(args))
    machine_file, units = machine("")
    assert daemon.install(machine_file, units, state=tmp_path / "state") == units / daemon.UNIT
    assert calls == [] and "engine daemon" in (units / daemon.UNIT).read_text()


def test_an_install_that_cannot_stop_the_daemons_unit_keeps_it(tmp_path, machine, monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda command, **kw: subprocess.CompletedProcess(command, 1, "", "no user bus"))
    machine_file, units = machine('core = "pull"\n')
    with pytest.raises(daemon.CannotRemoveUnit, match="no user bus"):
        daemon.install(machine_file, units, state=tmp_path / "state")
    assert (units / daemon.UNIT).read_text() == "old"
