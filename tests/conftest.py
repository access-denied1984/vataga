"""Shared fixtures of the suite."""
import ctypes
import importlib.util
import os
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

FAKES = Path(__file__).resolve().parent / "fakes"
PRIVATE_NAME_CHECK = "test_deny_terms.py"
ROLE_SKILLS = ("test-driven-development", "systematic-debugging", "verification-before-completion", "receiving-code-review")


def pytest_configure(config):
    config.addinivalue_line("markers", "real_describe: the test runs the real `describe` of the agent adapters")

if importlib.util.find_spec("pytest_timeout"):     # an environment installed before the `test` extra had it still runs
    import timeout_stacks  # noqa: E402, F401


@pytest.fixture(autouse=True)
def fake_hermes_first_on_path(monkeypatch):
    """No test starts the real `hermes`: the stand-in of tests/fakes comes first on PATH, in this process and in every
    child it starts. A test that needs board answers sets FAKE_HERMES_BOARD (see tests/fakes/hermes). Only the
    live run (HARNESS_LIVE=1: tests/live) talks to the real command."""
    if os.environ.get("HARNESS_LIVE") == "1":
        return
    monkeypatch.setenv("PATH", f"{FAKES}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.delenv("FAKE_HERMES_BOARD", raising=False)


@pytest.fixture(autouse=True)
def machine_ready(monkeypatch):
    """The daemon's check of the machine (`engine/machine_check.py`) finds nothing wrong: no test reads the real limits or the real disk through it.
    The test of the check itself calls its functions, or hands the daemon its own `machine_check`."""
    from vataga.engine import machine_check
    monkeypatch.setattr(machine_check, "causes", lambda *args: [])
    monkeypatch.setattr(machine_check, "unmet", lambda *args: [], raising=False)


def node_binary() -> str:
    """The `node` that runs the plugin's JavaScript tests: on PATH, else the newest nvm install (the project check
    runs with a PATH that does not include nvm). Missing node is a failure, not a skip."""
    found = shutil.which("node")
    if found:
        return found
    installs = sorted(Path.home().glob(".nvm/versions/node/*/bin/node"),
                      key=lambda p: [int(x) for x in p.parent.parent.name[1:].split(".")])
    if not installs:
        raise FileNotFoundError("node: not on PATH and no nvm install under ~/.nvm/versions/node")
    return str(installs[-1])


@pytest.fixture(autouse=True)
def own_engine_state(tmp_path_factory, monkeypatch):
    """No test reads or writes the engine state of the machine it runs on (`journal.state_root`, the `describe` cache
    among it): each test has its own. A test that sets XDG_STATE_HOME itself overrides it."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path_factory.mktemp("state")))


@pytest.fixture(autouse=True)
def own_leaders(monkeypatch):
    """The processes a test started, or its fakes of them, are not those of the next test: `processes.reap_leaders` polls every leader of the process."""
    from vataga.engine import processes
    monkeypatch.setattr(processes, "LEADERS", {})


@pytest.fixture(autouse=True)
def own_forbidden_words(request, tmp_path_factory, monkeypatch):
    """No test reads the machine's forbidden-word list: a guarded write refuses everything when the list cannot be read,
    so a test that passes only where the list exists fails on CI. Each test has its own empty list; a test sets
    VATAGA_DENY_TERMS itself to check words. The check that the repository names no private term
    (tests/test_deny_terms.py) keeps the machine's list."""
    if request.path.name == PRIVATE_NAME_CHECK:
        return
    words = tmp_path_factory.mktemp("deny") / "deny_terms.txt"
    words.write_text("")
    monkeypatch.setenv("VATAGA_DENY_TERMS", str(words))


@pytest.fixture(autouse=True)
def describe_starts_no_client(request, monkeypatch):
    """No test starts a real client to describe it: for an adapter whose program is a shipped one (`vataga.agents.<name>`),
    `describe.of` answers what that client with the shipped roles' skills installed would; an adapter a test points at
    its own program is described for real. A test of the real clients' `describe` is marked `real_describe`."""
    if request.node.get_closest_marker("real_describe") or os.environ.get("HARNESS_LIVE") == "1":
        return
    from vataga.engine import adapter_agent, describe
    real = describe.of

    def stand_in(loaded, adapter, client, now, *args, **kwargs):
        try:
            words = adapter_agent.program_of(loaded, adapter)
        except adapter_agent.AgentError:
            words = []
        shipped = next((word.removeprefix("vataga.agents.") for word in words if word.startswith("vataga.agents.")), None)
        if shipped is None:
            return real(loaded, adapter, client, now, *args, **kwargs)
        module = importlib.import_module(f"vataga.agents.{shipped}")
        return {"protocol": 1, "capabilities": dict(module.CAPABILITIES), "skills": [f"superpowers:{name}" for name in ROLE_SKILLS],
                "plugin": None, "hook_timeout": None, "version": "stand-in"}

    monkeypatch.setattr(describe, "of", stand_in)


def _parent_of(pid):
    """The parent of `pid`, 0 when its stat cannot be read."""
    try:
        with open(f"/proc/{pid}/stat", "rb") as file:
            stat = file.read()
        return int(stat[stat.rindex(b")") + 2:].split()[1])
    except (OSError, ValueError, IndexError):
        return 0


def _is_descendant(pid, ancestor, parents):
    """Whether `pid` is a descendant of `ancestor` by the parent chain (an orphan counts through the subreaper that adopted it).
    `parents` (pid -> parent pid) is filled on the way, so that a pid is read once; None: nothing is kept."""
    parents = {} if parents is None else parents
    for _ in range(4096):
        if pid == ancestor:
            return True
        if pid <= 1:
            return False
        if pid not in parents:
            parents[pid] = _parent_of(pid)
        pid = parents[pid]
    return False


@pytest.fixture(autouse=True)
def scan_sees_only_its_own_processes():
    """The scan of `processes.owned` runs over every process of the user, and one it cannot read, started after the run, makes a
    stop `unknown` (production's rule: doubt is `unknown`). A test must not depend on what else the host starts meanwhile (the
    sshd-session of a new login): a process that is not a descendant of the test and whose environ cannot be read is taken as
    holding no token. Pytest is a child subreaper, so a setsid child whose leader died (reparented) is still the test's own.
    The parents read are kept for one scan only: a pid may be another process by the next one."""
    from vataga.engine import processes
    libc = ctypes.CDLL(None, use_errno=True)
    libc.prctl(36, 1)           # PR_SET_CHILD_SUBREAPER
    real, scan, me = processes.environ_of, processes.owned, os.getpid()
    parents = None              # of the scan that runs

    def environ_of(pid):
        try:
            return real(pid)
        except OSError:
            if _is_descendant(pid, me, parents):
                raise
            return b""

    def owned(*args, **kwargs):
        nonlocal parents
        parents = {}
        try:
            return scan(*args, **kwargs)
        finally:
            parents = None
    patch = pytest.MonkeyPatch()        # its own: a test's `monkeypatch.undo()` must not lift the isolation
    patch.setattr(processes, "environ_of", environ_of)
    patch.setattr(processes, "owned", owned)
    yield
    patch.undo()
    libc.prctl(36, 0)


@pytest.fixture(autouse=True)
def loop_calls(request):
    """The daemon's loop is refused to a test that is not on `tests/engine/loop_left.toml` (`loop_guard`). Yields the refused calls so far;
    the test fails at its end when any is left."""
    from tests import loop_guard
    calls = []
    if not loop_guard.holds_for(request.path, getattr(request.node, "originalname", None) or request.node.name):
        yield calls
        return
    patch = pytest.MonkeyPatch()        # its own: a test's `monkeypatch.undo()` must not lift the guard
    lift = loop_guard.refuse(patch, calls)
    yield calls
    lift()
    assert not calls, f"the test drove the daemon's loop: {sorted(set(calls))} (tests/engine/loop_left.toml)"
