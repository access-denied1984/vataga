"""The suite does not depend on the machine it runs on: no test reads or writes the machine's engine state, and no test
starts a real client to describe it (tests/conftest.py)."""
import builtins
import io
import os
import sys
import time
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import pytest

from vataga import shipped
from vataga.common import deny_terms
from vataga.engine import describe, guard, settings
from vataga.engine.journal import state_root

ORIGINAL_LIST = os.environ.get("VATAGA_DENY_TERMS", "")     # read at import, as tests/test_deny_terms.py reads its list


def test_the_state_folder_is_the_tests_own(tmp_path_factory):
    assert state_root().is_relative_to(tmp_path_factory.getbasetemp())


def test_the_forbidden_words_are_the_tests_own_empty_list(tmp_path_factory):
    """A guarded write refuses everything when the list cannot be read; a test must not depend on the machine's list."""
    assert deny_terms.path().is_relative_to(tmp_path_factory.getbasetemp())
    assert deny_terms.load(deny_terms.path()) == []
    guard.Guard().check("a note", "any text")


def test_the_private_name_check_still_reads_the_machines_list():
    """The check that the repository names no private term reads the machine's list, never a test's own empty one."""
    found = [module for module in list(sys.modules.values()) if (getattr(module, "__file__", "") or "").endswith("tests/test_deny_terms.py")]
    if not found:
        pytest.skip("tests/test_deny_terms.py is not collected in this run")
    machine = deny_terms.path({key: value for key, value in os.environ.items() if key != deny_terms.ENV} | (
        {deny_terms.ENV: ORIGINAL_LIST} if ORIGINAL_LIST else {}))
    assert all(module.LIST == machine for module in found)


def test_describe_starts_no_client(tmp_path):
    loaded = settings.load(None, tmp_path / "machine.toml", "", shipped=shipped.DIR)
    found = describe.of(loaded, "claude", {"binary": str(tmp_path / "no-such-client")}, 0.0)
    assert isinstance(found, dict) and found["protocol"] == 1 and found["capabilities"]["isolates"]


def test_an_adapter_with_its_own_program_is_described_for_real(tmp_path):
    loaded = settings.load(None, tmp_path / "machine.toml", '[agents.claude]\nprogram = ["/no/such/adapter"]\n', shipped=shipped.DIR)
    assert isinstance(describe.of(loaded, "claude", {}, 0.0), str)


def test_the_stand_in_lists_every_skill_a_shipped_role_names(tmp_path):
    loaded = settings.load(None, tmp_path / "machine.toml", "", shipped=shipped.DIR)
    named = {skill for key in loaded.values if key.startswith("roles.") and key.endswith(".skills") for skill in loaded.value(key)}
    found = describe.of(loaded, "codex", {"binary": "codex"}, 0.0)
    assert isinstance(found, dict)
    listed = found["skills"]
    assert named and all(any(entry == name or entry.endswith(f":{name}") for entry in listed) for name in named)


@pytest.mark.real_describe
def test_a_test_may_ask_for_the_real_describe(tmp_path):
    loaded = settings.load(None, tmp_path / "machine.toml", "", shipped=shipped.DIR)
    found = describe.of(loaded, "claude", {"binary": str(tmp_path / "no-such-client")}, 0.0)
    assert isinstance(found, str)       # the real program ran and could not start the missing client


def test_the_scan_of_processes_ignores_an_unreadable_one_that_is_not_the_tests(tmp_path):
    """The fixture of tests/conftest.py covers every suite that stops real processes (tests/engine, tests/product): an unreadable
    environ of a process outside the test's tree reads as empty, one of its own descendants stays unreadable (doubt)."""
    import ctypes
    import signal
    import subprocess
    from vataga.engine import processes
    code = "import ctypes,time; ctypes.CDLL(None).prctl(4,0); time.sleep(60)"
    libc = ctypes.CDLL(None)
    libc.prctl(36, 0)           # not a subreaper for a moment, so that the orphan below goes to init, not to pytest
    try:
        stranger = int(subprocess.run(["sh", "-c", f"{sys.executable} -c '{code}' </dev/null >/dev/null 2>&1 & echo $!"],
                                      check=True, capture_output=True, text=True).stdout)
    finally:
        libc.prctl(36, 1)
    own = subprocess.Popen([sys.executable, "-c", code])
    try:
        for pid in (stranger, own.pid):
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                try:
                    (Path("/proc") / str(pid) / "environ").read_bytes()
                except OSError:
                    break
                time.sleep(0.01)
        assert processes.environ_of(stranger) == b""
        with pytest.raises(OSError):
            processes.environ_of(own.pid)
    finally:
        os.kill(stranger, signal.SIGKILL)
        own.kill()
        own.wait()


@pytest.fixture
def fake_processes(monkeypatch):
    """A stand-in /proc for `processes.owned`: `parents` (pid -> parent pid) are its processes, each of the user's and with an
    environ nobody may read; `reads` counts the reads of each /proc/<pid>/stat. The scan's own reads of a stat (the start time, the
    address space) are answered without one, so what is counted is what the scan isolation reads."""
    from vataga.engine import processes
    fake = SimpleNamespace(parents={}, reads=Counter())
    real_open, real_stat, real_listdir, real_pidfd_open = io.open, os.stat, os.listdir, os.pidfd_open

    def opened(path, mode="r", *args, **kwargs):
        parts = str(path).split("/")
        if parts[:2] != ["", "proc"] or len(parts) != 4 or not parts[2].isdigit() or int(parts[2]) not in fake.parents:
            return real_open(path, mode, *args, **kwargs)
        pid = int(parts[2])
        if parts[3] != "stat":
            raise PermissionError(path)
        fake.reads[pid] += 1
        stat = f"{pid} (a (b) c) S {fake.parents[pid]} {pid} {pid} 0"
        return io.BytesIO(stat.encode()) if "b" in mode else io.StringIO(stat)
    monkeypatch.setattr(builtins, "open", opened)
    monkeypatch.setattr(io, "open", opened)                     # what pathlib calls
    monkeypatch.setattr(os, "listdir", lambda path=".": [str(pid) for pid in fake.parents] if path == "/proc" else real_listdir(path))
    monkeypatch.setattr(os, "stat", lambda path, *args, **kwargs: real_stat(
        "/proc/self" if str(path).removeprefix("/proc/") in map(str, fake.parents) else path, *args, **kwargs))
    monkeypatch.setattr(os, "pidfd_open", lambda pid, *args: real_pidfd_open(os.getpid() if pid in fake.parents else pid, *args))
    monkeypatch.setattr(processes, "process_start", lambda pid: 1)
    monkeypatch.setattr(processes, "no_memory", lambda pid: False)
    monkeypatch.setattr(processes, "progress_of", lambda pid: ("S", 0, 0))     # no progress: the scan gives up after its tries
    monkeypatch.setattr(processes, "SCAN_PAUSE", 0)
    return fake


FAKE_PID = 10_000_000           # above the largest pid of Linux (4194304), so no real process has it


def chain(first, depth, top):
    """`depth` processes from the pid `first` on, each the child of the next, the last one the child of `top`."""
    return {pid: pid + 1 for pid in range(first, first + depth - 1)} | {first + depth - 1: top}


def test_scan_isolation_is_cheap(fake_processes):
    """One scan reads the stat of a process at most once, however many processes share it as an ancestor and however often the scan
    tries again; the verdicts stay: a stranger holds no token, a descendant of the test is in doubt."""
    from vataga.engine import processes
    depth, count = 40, 50
    deep, own, orphan = FAKE_PID, FAKE_PID + 1000, FAKE_PID + 2000
    strangers = chain(deep, depth, 1) | {deep + 100 + n: deep for n in range(count)}
    fake_processes.parents.update(strangers)
    assert processes.owned("no-such-token").certain is True
    assert set(fake_processes.reads) == set(strangers) and max(fake_processes.reads.values()) == 1
    for family in (chain(own, depth, os.getpid()) | {own + 100 + n: own for n in range(count)},
                   {orphan: os.getpid()}):                      # a child whose leader died, adopted by the subreaper
        fake_processes.parents.clear()
        fake_processes.parents.update(strangers | family)
        fake_processes.reads.clear()
        assert processes.owned("no-such-token").certain is False
        assert max(fake_processes.reads.values()) == 1
        assert processes.environ_of(deep) == b""
        for pid in family:
            with pytest.raises(OSError):
                processes.environ_of(pid)


def test_the_scan_isolation_keeps_nothing_after_a_scan(fake_processes):
    """The number of a gone process may be given to another one: neither the next scan nor a later read uses an old parent."""
    from vataga.engine import processes
    fake_processes.parents[FAKE_PID] = 1
    assert processes.owned("no-such-token").certain is True
    fake_processes.parents[FAKE_PID] = os.getpid()
    with pytest.raises(OSError):
        processes.environ_of(FAKE_PID)
    assert processes.owned("no-such-token").certain is False
    fake_processes.parents[FAKE_PID] = 1
    assert processes.environ_of(FAKE_PID) == b""
    assert processes.owned("no-such-token").certain is True
