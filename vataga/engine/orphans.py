"""The watcher an earlier release left behind, and the mark that kept it off the core's runs.

That release's daemon started a watcher as a process of its own, in its own session: one per machine (`<state>/daemon/watcher.lock`), which
never ends by itself and stops the runs when nobody holds the daemon's lock. Without a daemon that lock is always free, so a core that starts,
and an install that takes the daemon's unit away, end the watcher (`end_watcher`). It spares a run whose folder holds the file `core` (`CORE`),
which the core writes in this release too, for a watcher still running.
"""
import fcntl
import logging
import os
import select
import signal
from contextlib import contextmanager
from pathlib import Path

LOG = logging.getLogger("vataga.orphans")
WATCHER = "watcher.lock"
CORE = "core"           # the empty file of a run's folder that says the core holds its task


@contextmanager
def held(directory, name=WATCHER):
    """Hold a lock file of the daemon's folder without waiting; yields whether it was free."""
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
