"""A daemon is gone only when nobody holds its lock.

The unit runs with `KillMode=process`, so a restart finds its agents and checks still going. The watcher (`python -m
vataga.engine.orphans`) is a process of its own that the daemon starts in a new session, so that stopping the unit leaves it alone:
one per machine (`watcher.lock`), and it never ends by itself. It looks at the daemon's lock every few seconds:

- the lock is held: a daemon serves, whatever its ticks do; it removes `<state>/daemon/gone_since` when it takes the lock;
- the lock is free: the watcher writes `gone_since` (the first time it finds the lock free). When `daemon.orphan_grace` seconds have
  passed since then, it marks each run `stopped_by = watcher` in its state folder and stops it (SIGTERM, SIGKILL after
  `daemon.stop_grace`), and goes on watching: the next daemon that starts records those runs as lost, `daemon gone`.

A core that starts, and an install that takes the daemon's unit away, end the watcher (`end_watcher`): without a daemon the lock is always free.

The journal entries are the daemon's: the watcher only signals. It keeps the code of the release that started it, so it reads of a run
only what every format has (`processes.launch_info`), never `read_launch`.
"""
import fcntl
import logging
import os
import select
import signal
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from . import processes

LOG = logging.getLogger("vataga.orphans")
GONE_SINCE, LOCK, WATCHER = "gone_since", "lock", "watcher.lock"      # `lock` is the file the daemon holds while it serves
CORE = "core"           # the empty file of a run's folder that says the core holds its task: the daemon's death stops no such run
GIVE_UP = 30                                                # seconds after SIGKILL that the watcher waits for a run to be gone
POLL = 1


def gone_since(directory):
    """When the watcher first found the daemon's lock free (this absence), None when a daemon holds it or none was missed."""
    try:
        return float((Path(directory) / GONE_SINCE).read_text())
    except (OSError, ValueError):
        return None


def mark_gone(directory, now):
    """Record that nobody held the lock at `now`."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / GONE_SINCE
    temporary = path.with_suffix(".tmp")
    temporary.write_text(repr(now))
    os.replace(temporary, path)


def arrived(directory):
    """A daemon took the lock: the absence is over."""
    try:
        (Path(directory) / GONE_SINCE).unlink()
    except FileNotFoundError:
        pass


@contextmanager
def held(directory, name=LOCK):
    """Hold a lock file of the daemon's folder without waiting; yields whether it was free. With `lock` this keeps a daemon from starting."""
    path = Path(directory) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True


def holders(path):
    """The other processes of this user that have the file at `path` open."""
    wanted, found = os.stat(path), []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit() or int(entry.name) == os.getpid():
            continue
        try:
            for descriptor in (entry / "fd").iterdir():
                opened = os.stat(descriptor)
                if (opened.st_dev, opened.st_ino) == (wanted.st_dev, wanted.st_ino):
                    found.append(int(entry.name))
                    break
        except OSError:         # gone meanwhile, or another user's
            continue
    return found


def end_watcher(directory, wait=5):
    """End the watcher of the daemon's folder `directory`, the holder of `watcher.lock`: SIGTERM, SIGKILL after `wait` seconds. It returns
    once the watcher is gone, so that it stops no run afterwards."""
    path = Path(directory) / WATCHER
    if not path.exists():
        return
    with held(directory, WATCHER) as free:
        if free:
            return
    for pid in holders(path):
        try:
            descriptor = os.pidfd_open(pid)
        except ProcessLookupError:
            continue
        try:
            for number in (signal.SIGTERM, signal.SIGKILL):
                signal.pidfd_send_signal(descriptor, number)
                if select.select([descriptor], [], [], wait)[0]:
                    LOG.info("the watcher of an earlier release is ended (pid %s)", pid)
                    break
        except ProcessLookupError:
            pass
        finally:
            os.close(descriptor)


def candidates(roots):
    """The runs under the state folders `roots` that may still run, as `processes.launch_info` reads them (and their `home`): a token,
    and no `exit` unless the leader lives. A run the core marked (`CORE`) is the core's, not the daemon's: it is left out."""
    for root in roots:
        for home in sorted(Path(root).glob("*")):
            if (home / CORE).exists():
                continue
            info = processes.launch_info(home)
            if not info.get("run_token"):
                continue
            leader = processes.alive(info) if info.get("started") is not None else processes.process_start(info.get("pid")) is not None
            if not (home / "exit").exists() or leader:
                yield {**info, "home": home}


def stop_runs(roots, stop_grace, clock=time.time, sleep=time.sleep):
    """Mark every run under `roots` that may still run as stopped by the watcher, then SIGTERM to every process of it, SIGKILL after
    `stop_grace` seconds, until none is left (or `GIVE_UP` seconds after the SIGKILL)."""
    start = clock()
    while True:
        waited = clock() - start
        states = []
        for info in candidates(roots):
            marker = info["home"] / processes.STOPPED_BY
            if not marker.exists():
                marker.write_text(processes.WATCHER)
            states.append(processes.stop_run(info, waited > stop_grace, clock()))
        if "signalled" not in states or waited > stop_grace + GIVE_UP:
            return states
        sleep(POLL)


def look(directory, roots, grace, stop_grace, clock=time.time, sleep=time.sleep, stopped=None):
    """One look at the lock. Held: nothing (a daemon serves). Free: the time is marked the first time; once `grace` seconds have passed
    since it, the runs are stopped (with the lock held, so that no daemon starts meanwhile). `stopped`: the mark of the absence whose runs
    were stopped already; they are not looked for again. Returns the mark of the absence whose runs are stopped, None when there is none."""
    with held(directory) as free:
        if not free:
            return None
        now = clock()
        since = gone_since(directory)
        if since is None:
            since = now
            mark_gone(directory, now)
        if since == stopped:
            return stopped
        if grace > 0 and now - since <= grace:
            return None
        stop_runs(roots, stop_grace, clock, sleep)
        return since


def watch(machine_file, state=None, interval=10, roots=None, clock=time.time, sleep=time.sleep, stop=None):
    """The watcher: one per machine (its own lock), until `stop` (an Event) is set; it goes on after it stopped the runs of a gone daemon.
    `sleep` is the pause of the stop of the runs, `stop.wait(interval)` the one between two looks."""
    from . import daemon, settings
    from .. import shipped
    from .adapters import command_check
    directory = daemon.folder(state)
    roots = roots if roots is not None else [processes.STATE, command_check.STATE]
    stop = stop if stop is not None else threading.Event()
    with held(directory, WATCHER) as first:
        if not first:
            return
        stopped, loaded, stamp = None, None, None
        while not stop.is_set():
            try:
                # the settings are parsed again only when the machine file changed: they are the file's and the shipped defaults of this release
                seen = Path(machine_file).stat()
                seen = (seen.st_mtime_ns, seen.st_size)
            except OSError:
                seen = None
            try:
                if loaded is None or seen != stamp:
                    loaded, stamp = settings.load(None, machine_file, shipped=shipped.DIR, others_stop=True), seen
                stopped = look(directory, roots, loaded.value("daemon.orphan_grace"), loaded.value("daemon.stop_grace"), clock, sleep, stopped)
            except Exception:       # the watcher outlives a settings file being written or a run folder that cannot be read
                LOG.exception("the watcher could not look")
            if stop.wait(interval):
                return


def spawn(machine_file, state=None):
    """Start the watcher apart from the daemon (a new session, no inherited descriptors): `KillMode=process` leaves it running."""
    command = [sys.executable, "-m", "vataga.engine.orphans", str(machine_file)] + ([str(state)] if state else [])
    subprocess.Popen(command, env={**os.environ, processes.WATCHER_ENV: "1"}, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True, close_fds=True)


if __name__ == "__main__":
    watch(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None)
