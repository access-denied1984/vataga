"""The scan of `processes.owned` over a process whose environ cannot be read: what /proc says of it and the clock are the test's."""
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from vataga.engine import processes

TOKEN = "a-token"
MARKED = f"{processes.TOKEN_ENV}={TOKEN}".encode()


@pytest.fixture
def scanned(monkeypatch):
    """The only process the scan sees: a live child. Its environ raises until `readable_at` reads were made (None: always); `stat` and
    `schedstat` give, from the number of reads so far, its (state, utime) and its run time. `now` moves by the pauses only."""
    child = subprocess.Popen(["sleep", "60"])
    found = SimpleNamespace(pid=child.pid, reads=0, now=0.0, readable_at=None, stat=lambda reads: ("S", 0), schedstat=lambda reads: 0)
    fields = Path(f"/proc/{child.pid}/stat").read_text().rsplit(") ", 1)[1].split()
    fields[20] = "1048576"                                      # vsize: it has an address space
    real_read, real_listdir = Path.read_text, os.listdir

    def environ_of(pid):
        found.reads += 1
        if found.readable_at is None or found.reads < found.readable_at:
            raise PermissionError(pid)
        return MARKED

    def read_text(self, *args, **kwargs):
        if str(self) == f"/proc/{child.pid}/stat":
            fields[0], fields[11] = found.stat(found.reads)[0], str(found.stat(found.reads)[1])
            return f"{child.pid} (a name) " + " ".join(fields)
        if str(self) == f"/proc/{child.pid}/schedstat":
            if found.schedstat is None:
                raise FileNotFoundError(str(self))
            return f"{found.schedstat(found.reads)} 0 1\n"
        return real_read(self, *args, **kwargs)

    def sleep(seconds):
        found.now += seconds
        assert found.now < 60, "the scan does not end"

    monkeypatch.setattr(processes, "environ_of", environ_of)
    monkeypatch.setattr(Path, "read_text", read_text)
    monkeypatch.setattr(os, "listdir", lambda path=".": [str(child.pid)] if path == "/proc" else real_listdir(path))
    monkeypatch.setattr(processes, "time", SimpleNamespace(monotonic=lambda: found.now, sleep=sleep))
    yield found
    monkeypatch.undo()
    child.kill()
    child.wait()


def scan(since=None):
    """`(certain, the pids found)` of one scan."""
    found = processes.owned(TOKEN, since)
    try:
        return found.certain, [int(Path(f"/proc/self/fdinfo/{fd}").read_text().split("Pid:")[1].split()[0]) for fd in found.fds]
    finally:
        found.close()


@pytest.mark.parametrize("stat,schedstat", [
    (lambda reads: ("R", 0), lambda reads: reads * 1000),       # the run time
    (lambda reads: ("R", reads), lambda reads: 0),              # utime
    (lambda reads: ("R", reads), None),                         # utime, on a kernel with no schedstat
    (lambda reads: ("RD"[reads % 2], 0), lambda reads: 0),      # the state
], ids=["run time", "cpu time", "no schedstat", "state"])
def test_an_unreadable_process_that_makes_progress_is_waited_for(scanned, stat, schedstat):
    scanned.stat, scanned.schedstat = stat, schedstat
    scanned.readable_at = 5 * processes.SCAN_TRIES
    assert scan() == (True, [scanned.pid])


def test_a_pause_in_the_progress_shorter_than_the_tries_is_waited_out(scanned):
    scanned.schedstat = lambda reads: reads // (processes.SCAN_TRIES - 1)
    scanned.readable_at = 5 * processes.SCAN_TRIES
    assert scan() == (True, [scanned.pid])


def test_an_unreadable_process_that_exits_late_is_not_in_doubt(scanned):
    ends = 5 * processes.SCAN_TRIES
    scanned.stat = lambda reads: ("Z" if reads >= ends else "R", reads)
    assert scan() == (True, [])
    assert scanned.reads == ends


def test_a_process_that_is_gone_has_no_progress():
    child = subprocess.Popen(["true"])
    child.wait()
    assert processes.progress_of(child.pid) is None


def test_an_unreadable_process_with_no_progress_is_in_doubt_after_the_tries(scanned):
    assert scan() == (False, [])
    assert scanned.reads == processes.SCAN_TRIES and scanned.now < 1


def test_an_unreadable_process_older_than_the_launch_is_not_waited_for(scanned):
    scanned.schedstat = lambda reads: reads
    assert scan(since=processes.process_start(scanned.pid) + 1) == (True, [])
    assert scanned.reads == 1


def test_an_unreadable_process_that_runs_forever_is_in_doubt_at_the_ceiling(scanned):
    scanned.schedstat = lambda reads: reads
    assert scan() == (False, [])
    assert scanned.reads > processes.SCAN_TRIES
    assert scanned.now == pytest.approx(processes.SCAN_MAX, abs=2 * processes.SCAN_PAUSE)


# ---- the leaders of runs

@pytest.fixture
def leaders():
    """`processes.LEADERS` empty for the test; what a test leaves in it is killed and dropped."""
    before = dict(processes.LEADERS)
    processes.LEADERS.clear()
    yield processes.LEADERS
    for child in processes.LEADERS.values():
        child.kill()
        child.wait()
    processes.LEADERS.clear()
    processes.LEADERS.update(before)


def ended(child):
    """Wait until the child has exited, without reaping it (it stays a zombie until someone polls it)."""
    os.waitid(os.P_PID, child.pid, os.WEXITED | os.WNOWAIT)


def test_reap_leaders_returns_and_drops_the_leaders_that_exited(leaders):
    gone, going = subprocess.Popen(["true"]), subprocess.Popen(["sleep", "60"])
    leaders.update({"gone": gone, "going": going})
    ended(gone)
    assert processes.reap_leaders() == ["gone"]
    assert list(leaders) == ["going"]
    assert gone.returncode == 0, "it was reaped"
    assert processes.reap_leaders() == []


def test_reap_leaders_leaves_a_child_that_is_not_a_leader_its_exit_code(leaders):
    """A step's own command (`git push`) is a child of the process too; its exit code is its own."""
    own = subprocess.Popen(["sh", "-c", "exit 7"])
    ended(own)
    processes.reap_leaders()
    assert own.wait() == 7


def test_reap_one_reaps_a_leader_by_its_handle_and_drops_it(leaders):
    gone = subprocess.Popen(["true"])
    leaders["h"] = gone
    ended(gone)
    processes.reap("h")
    assert gone.returncode == 0 and "h" not in leaders
    processes.reap("unknown")       # no leader of the handle: nothing happens
