"""A daemon is gone only when nobody holds its lock: after `daemon.orphan_grace` seconds without a holder the watcher stops the runs
and marks each `stopped_by = watcher`; it keeps watching, one per machine, until it is told to stop."""
import json
import os
import re
import signal
import subprocess
import threading
import time
from pathlib import Path

import pytest

from tests.engine import shell_agent
from tests.engine.pace import WAIT, Pace, Time
from tests.engine.test_daemon import machine  # noqa: F401  (fixture)
from vataga import shipped
from vataga.engine import daemon, orphans, processes, settings

ROOT = Path(__file__).resolve().parents[2]
NEWER = processes.FORMAT + 1


def test_setting_documented(tmp_path):
    loaded = settings.load(None, machine_file=tmp_path / "machine.toml", shipped=shipped.DIR)
    assert loaded.value("daemon.orphan_grace") == 600
    assert re.search(r"^\| `daemon\.orphan_grace` \| 600 \|", (ROOT / "docs" / "engine-trackers.md").read_text(), re.M)
    assert "daemon.orphan_grace" in (ROOT / "docs" / "engine-settings.md").read_text()
    assert "orphan_grace" in (ROOT / "vataga" / "shipped" / "defaults.toml").read_text()


def test_setting_documented_ignores_the_machine_file_of_the_host(tmp_path, monkeypatch):
    """The host's ~/.config/vataga/engine.toml, whatever it holds (here an obsolete key), never reaches the shipped-default check."""
    home = tmp_path / "home"
    (home / ".config" / "vataga").mkdir(parents=True)
    (home / ".config" / "vataga" / settings.ENGINE_FILE).write_text('[worker]\nsplit = "x"\n')
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv(settings.ENV_CONFIG, raising=False)
    with pytest.raises(settings.SettingsError):        # the hazard: an unisolated load reads the host file
        settings.load(None, None, shipped=shipped.DIR)
    test_setting_documented(tmp_path)


def test_nothing_of_the_old_ways_is_left():
    assert not hasattr(orphans, "beat") and not hasattr(orphans, "expired")
    assert not hasattr(daemon.Daemon, "stop_orphans")


def test_a_daemon_writes_no_heartbeat(machine):
    found = machine.daemon()
    found.tick()
    assert not (machine.state / "daemon" / "alive").exists()


@pytest.fixture
def run_of(tmp_path):
    """A real run under the process adapter, in a temporary state."""
    adapter = shell_agent.agent(tmp_path / "agents")
    work = tmp_path / "work"
    work.mkdir()
    shell_agent.start(adapter, work, "sleep 60", handle="h")
    end = time.monotonic() + 10
    while not holds(token_of(tmp_path)):        # the run's processes come up
        assert time.monotonic() < end, "the run did not start"
        time.sleep(0.01)
    yield adapter, tmp_path
    found = processes.owned(token_of(tmp_path))
    for fd in found.fds:
        signal.pidfd_send_signal(fd, signal.SIGKILL)
    found.close()


def holds(token):
    found = processes.owned(token)
    try:
        return bool(found.fds)
    finally:
        found.close()


def token_of(tmp_path):
    return json.loads((tmp_path / "agents" / "h" / "agent.json").read_text())["run_token"]


def look(tmp_path, now, grace=600, stopped=None):
    clock = Time(now)
    return orphans.look(tmp_path / "daemon", [tmp_path / "agents"], grace, 1, clock, clock.sleep, stopped)


@pytest.fixture
def stops(monkeypatch):
    """`orphans.stop_runs` replaced by a record of its calls: the grace rule lives in `look`, it needs no process."""
    calls = []
    monkeypatch.setattr(orphans, "stop_runs", lambda *args: calls.append(args))
    return calls


def test_the_first_look_at_a_free_lock_marks_the_time_and_stops_nothing(tmp_path, stops):
    assert look(tmp_path, 1000.0) is None
    assert orphans.gone_since(tmp_path / "daemon") == 1000.0 and stops == []


def test_the_grace_is_counted_from_gone_since(tmp_path, stops):
    look(tmp_path, 1000.0)
    assert look(tmp_path, 1600.0) is None and stops == []               # the grace is not over yet
    assert look(tmp_path, 1601.0) == 1000.0 and len(stops) == 1


def test_a_zero_grace_stops_at_the_first_look(tmp_path, stops):
    assert look(tmp_path, 1000.0, grace=0) == 1000.0 and len(stops) == 1


def test_the_stop_signals_the_run_and_marks_it_stopped_by_the_watcher(run_of):
    _, tmp = run_of
    assert look(tmp, 1000.0, grace=0) == 1000.0
    assert not processes.owned(token_of(tmp)).fds
    assert (tmp / "agents" / "h" / processes.STOPPED_BY).read_text() == processes.WATCHER


def test_a_held_lock_is_never_gone(tmp_path, stops):
    with orphans.held(tmp_path / "daemon") as free:
        assert free
        assert look(tmp_path, 1000.0, grace=0) is None
    assert orphans.gone_since(tmp_path / "daemon") is None and stops == []


def test_a_daemon_that_takes_the_lock_takes_the_mark_away(tmp_path, stops):
    look(tmp_path, 1000.0)
    with daemon.serving(tmp_path):
        assert orphans.gone_since(tmp_path / "daemon") is None


def test_a_gone_time_is_stopped_once_and_the_next_one_again(tmp_path, stops):
    look(tmp_path, 1000.0)
    done = look(tmp_path, 2000.0)
    assert done == 1000.0 and look(tmp_path, 3000.0, stopped=done) == done and len(stops) == 1      # not scanned again
    with daemon.serving(tmp_path):
        pass
    look(tmp_path, 4000.0)
    assert look(tmp_path, 5000.0, stopped=done) == 4000.0 and len(stops) == 2


def test_the_watcher_signals_a_run_of_a_newer_format(run_of):
    """It reads the token and the pid only: those every format has."""
    _, tmp = run_of
    record = tmp / "agents" / "h" / "agent.json"
    info = json.loads(record.read_text())
    record.write_text(json.dumps({**info, "format": NEWER, "other": {"a": 1}}))
    assert processes.launch_identity(tmp / "agents" / "h") == (info["run_token"], info["pid"])
    look(tmp, 1000.0, grace=0)
    assert not processes.owned(info["run_token"]).fds


def test_launch_identity_reads_every_format_and_none_when_unreadable(tmp_path):
    for name, content in (("a", {"pid": 3, "run_token": "t"}), ("b", {"format": NEWER, "pid": None, "run_token": "u"})):
        (tmp_path / name).mkdir()
        (tmp_path / name / "agent.json").write_text(json.dumps(content))
    (tmp_path / "c").mkdir()
    (tmp_path / "c" / "run.json").write_text(json.dumps({"run_token": "v", "pid": 5}))
    (tmp_path / "d").mkdir()
    (tmp_path / "d" / "run.json").write_text("{")
    assert [processes.launch_identity(tmp_path / n) for n in "abcde"] == [("t", 3), ("u", None), ("v", 5), (None, None), (None, None)]


def test_a_run_that_ended_is_no_candidate(tmp_path):
    for name, token, pid in (("done", "a", 2 ** 22 + 5), ("going", "b", os.getpid())):
        (tmp_path / name).mkdir()
        (tmp_path / name / "agent.json").write_text(json.dumps({"run_token": token, "pid": pid}))
        (tmp_path / name / "exit").write_text("0")
    (tmp_path / "bare").mkdir()
    assert [info["run_token"] for info in orphans.candidates([tmp_path])] == ["b"]


# ---- the watcher as a process of its own

def watching(tmp_path, clock, roots=()):
    machine_file = tmp_path / "machine.toml"
    machine_file.write_text("")
    stop = Pace()
    thread = threading.Thread(target=orphans.watch, args=(machine_file, tmp_path), kwargs=dict(
        roots=[tmp_path / "agents", *roots], clock=clock, sleep=clock.sleep, stop=stop), daemon=True)
    thread.start()
    assert stop.looked.wait(WAIT)
    return stop, thread


def test_the_watcher_goes_on_after_it_stopped_the_runs_and_ends_when_told(run_of):
    _, tmp = run_of
    clock = Time(1000.0)
    stop, thread = watching(tmp, clock)
    assert orphans.gone_since(tmp / "daemon") == 1000.0
    clock.now = 1601.0
    stop.look()
    assert not processes.owned(token_of(tmp)).fds
    with daemon.serving(tmp):                   # a daemon is back, and goes again
        pass
    clock.now = 5000.0
    stop.look()
    assert orphans.gone_since(tmp / "daemon") == 5000.0 and thread.is_alive()
    stop.end(thread)


def test_there_is_one_watcher_per_machine(tmp_path):
    stop, thread = watching(tmp_path, Time(1000.0))
    second = threading.Thread(target=orphans.watch, args=(tmp_path / "machine.toml", tmp_path), kwargs=dict(
        roots=[], clock=Time(1.0), sleep=lambda seconds: None, stop=Pace()), daemon=True)
    second.start()
    second.join(WAIT)
    assert not second.is_alive() and thread.is_alive()
    stop.end(thread)


def test_watcher_is_not_an_old_process(tmp_path, monkeypatch):
    """The watcher lives in the service cgroup without a run token; it must not keep a handle made before tokens `unknown`."""
    env = {**os.environ, processes.WATCHER_ENV: "1"}
    env.pop(processes.TOKEN_ENV, None)
    watcher = subprocess.Popen(["sleep", "30"], env=env)
    plain_env = {k: v for k, v in os.environ.items() if k not in (processes.TOKEN_ENV, processes.WATCHER_ENV)}
    plain = subprocess.Popen(["sleep", "30"], env=plain_env)
    try:
        time.sleep(0.2)
        monkeypatch.setattr(processes, "service_procs", lambda: [watcher.pid])
        assert processes.old_processes_alive() is False
        assert processes.stop_old({"pid": None}) == "gone"
        monkeypatch.setattr(processes, "service_procs", lambda: [watcher.pid, plain.pid])
        assert processes.old_processes_alive() is True
    finally:
        watcher.kill(); plain.kill()
        watcher.wait(); plain.wait()


def test_spawn_marks_the_watcher(tmp_path, monkeypatch):
    seen = {}
    monkeypatch.setattr(orphans.subprocess, "Popen", lambda command, **kw: seen.update(kw))
    orphans.spawn(tmp_path / "machine.toml")
    assert seen["env"][processes.WATCHER_ENV] == "1" and seen["start_new_session"] is True


def test_a_run_the_core_marked_is_no_candidate_of_the_watcher(tmp_path):
    """ADR 0015 decision 9: the core's runs outlive the daemon, so the watcher of the daemon's death leaves them alone."""
    for name in ("daemons", "cores"):
        home = tmp_path / name
        home.mkdir()
        (home / "agent.json").write_text(json.dumps({"format": processes.FORMAT, "run_token": f"t-{name}", "pid": os.getpid(),
                                                      "started": processes.process_start(os.getpid())}))
    (tmp_path / "cores" / orphans.CORE).touch()
    assert [found["home"].name for found in orphans.candidates([tmp_path])] == ["daemons"]


def test_the_watcher_reads_the_settings_again_only_when_the_machine_file_changed(tmp_path, monkeypatch):
    machine_file = tmp_path / "machine.toml"
    machine_file.write_text("")
    loads, waits = [], []
    real = settings.load
    monkeypatch.setattr(settings, "load", lambda *a, **kw: (loads.append(1), real(*a, **kw))[1])
    monkeypatch.setattr(orphans, "look", lambda *a, **kw: None)

    class Stop(threading.Event):
        def wait(self, interval):
            waits.append(1)
            if len(waits) == 3:
                machine_file.write_text("[daemon]\norphan_grace = 5\n")
                os.utime(machine_file, ns=(time.time_ns() + 10 ** 9,) * 2)
            return len(waits) >= 5
    orphans.watch(machine_file, tmp_path / "state", interval=0, roots=[], stop=Stop())
    assert len(waits) == 5 and len(loads) == 2      # the first look, and the one after the file changed
