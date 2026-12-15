"""The orphan wrapper (runtimes/watch.py): fakes of the child process and of `/proc`; the clock is a counter."""
import subprocess
import sys

from vataga.engine import runtimes
from vataga.engine.runtimes import system, watch


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class Child:
    """A server that exits with `code` after `lives` seconds; `wait(timeout)` advances the clock by `timeout`."""

    def __init__(self, clock, lives=float("inf"), code=0):
        self.clock, self.lives, self.code, self.waits, self.terminated = clock, lives, code, [], False

    def wait(self, timeout=None):
        if self.terminated:
            return -15
        self.waits.append(timeout)
        if self.clock.now + timeout >= self.lives:
            self.clock.now = self.lives
            return self.code
        self.clock.now += timeout
        raise subprocess.TimeoutExpired("server", timeout)

    def terminate(self):
        self.terminated = True

    def kill(self):
        self.terminated = True


def proc(tmp_path, monkeypatch, pids):
    """`/proc` with `{pid: start ticks}`."""
    root = tmp_path / "proc"
    for pid, ticks in pids.items():
        (root / str(pid)).mkdir(parents=True, exist_ok=True)
        (root / str(pid) / "stat").write_text(f"{pid} (x y) S " + " ".join(["0"] * 18 + [str(ticks)] + ["0"] * 5))
    monkeypatch.setattr(system, "PROC", root)
    return root


def run(tmp_path, clock, child, orphan_after=30, interval=5):
    return watch.watch(tmp_path / "state", "box", ["server"], orphan_after, interval, popen=lambda argv: child, clock=clock)


def test_watch_null_engine_stops_after_orphan_after(tmp_path, monkeypatch):
    proc(tmp_path, monkeypatch, {})
    clock = Clock()
    child = Child(clock)
    run(tmp_path, clock, child)
    assert child.terminated and 30 <= clock.now <= 35


def test_watch_stops_server_when_engine_gone(tmp_path, monkeypatch):
    proc(tmp_path, monkeypatch, {})
    runtimes.own(tmp_path / "state", "box", 99, 5.0)
    clock = Clock()
    child = Child(clock)
    run(tmp_path, clock, child)
    assert child.terminated and 30 <= clock.now <= 35


def test_watch_keeps_server_while_engine_pid_lives(tmp_path, monkeypatch):
    proc(tmp_path, monkeypatch, {99: 5})
    runtimes.own(tmp_path / "state", "box", 99, 5.0)
    clock = Clock()
    child = Child(clock, lives=10_000)
    assert run(tmp_path, clock, child) == 0
    assert not child.terminated and clock.now == 10_000


def test_watch_stops_on_pid_reuse(tmp_path, monkeypatch):
    proc(tmp_path, monkeypatch, {99: 777})
    runtimes.own(tmp_path / "state", "box", 99, 5.0)
    clock = Clock()
    child = Child(clock)
    run(tmp_path, clock, child)
    assert child.terminated


def test_watch_engine_back_resets_the_count(tmp_path, monkeypatch):
    proc(tmp_path, monkeypatch, {})
    runtimes.own(tmp_path / "state", "box", 99, 5.0)
    clock = Clock()
    child = Child(clock, lives=100)
    real = watch.engine_alive
    monkeypatch.setattr(watch, "engine_alive", lambda s, p: clock.now % 40 >= 20 or real(s, p))   # absent 20 s, back 20 s
    assert run(tmp_path, clock, child) == 0 and not child.terminated


def test_watch_checks_every_watch_interval(tmp_path, monkeypatch):
    proc(tmp_path, monkeypatch, {})
    clock = Clock()
    child = Child(clock)
    run(tmp_path, clock, child, interval=7)
    assert child.waits and set(child.waits[:-1]) == {7}


def test_watch_passes_server_exit_code(tmp_path, monkeypatch):
    proc(tmp_path, monkeypatch, {99: 5})
    runtimes.own(tmp_path / "state", "box", 99, 5.0)
    clock = Clock()
    assert run(tmp_path, clock, Child(clock, lives=12, code=3)) == 3


def test_main_wraps_real_process(tmp_path):
    state = tmp_path / "state"
    done = subprocess.run([sys.executable, "-m", "vataga.engine.runtimes.watch", str(state), "box", "30", "5", "--", sys.executable, "-c", "raise SystemExit(4)"],
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 4


def test_main_uses_values_given_on_argv(tmp_path, monkeypatch):
    seen = {}
    monkeypatch.setattr(watch, "watch", lambda state, p, server, after, interval, **kw: seen.update(args=(str(state), p, server, after, interval)) or 0)
    assert watch.main(["/s", "box", "30", "2.5", "--", "srv", "-x"]) == 0
    assert seen["args"] == ("/s", "box", ["srv", "-x"], 30, 2.5)


def test_watch_kills_a_server_that_ignores_terminate(tmp_path, monkeypatch):
    proc(tmp_path, monkeypatch, {})
    clock = Clock()

    class Stubborn(Child):
        killed = False

        def wait(self, timeout=None):
            if self.killed:
                return -9
            if self.terminated:
                self.waits.append(timeout)
                raise subprocess.TimeoutExpired("server", timeout)
            return super().wait(timeout)

        def kill(self):
            self.killed = True
    child = Stubborn(clock)
    assert run(tmp_path, clock, child, interval=1) == -9
    assert child.killed and child.waits[-1] == watch.KILL_GRACE
