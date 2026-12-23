"""A task page names the commits its machine has not pushed (C15)."""
from tests.engine.fleet_test_ports import start_hub
import json

import pytest

from tests.engine.test_daemon import Machine, REPOSITORY
from tests.engine.test_fleet_hub import CAPS
from vataga.engine import api
from vataga.engine.fleet import claims, store

REF = f"{REPOSITORY}#1"
TERM = (1, "alpha")
EPOCH = "a" * 32


@pytest.fixture
def machine(tmp_path, monkeypatch):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    found = Machine(tmp_path)
    found.hub = (f'machines = ["alpha", "beta", "gamma"]\n[machine]\nname = "alpha"\n[api]\ntoken_file = "{tmp_path / "api.token"}"\n'
                 f'[hub]\nport = 1\n[queue]\nparallel = 2\n')
    found.set(found.hub)
    return found


@pytest.fixture
def server(machine):
    for name in ("alpha", "beta", "gamma"):
        store.save_machine(machine.state, store.Machine(name, f"synthetic-{name}", store.now_text(), store.now_text(), hub=name == "alpha", capabilities=CAPS))
    daemon = machine.daemon()
    daemon.fleet.start(daemon)
    found = api.Server(daemon, daemon.loaded, ports=(0, 0))
    start_hub(found)
    yield found
    found.stop()
    daemon.fleet.stop()


def lease(state, machine="beta", ahead=None):
    """`REF` leased to `machine`, which reported `ahead` commits (None: it reported none) and claims it begun."""
    store.grant(state, REF, machine, TERM)
    if ahead is not None:
        store.touch_machine(state, machine, f"synthetic-{machine}", {"ahead": {REF: {"count": ahead, "at": "2026-12-01T10:00:00+00:00"}}})
    claims.register(state, machine, f"synthetic-{machine}", claims.Report(EPOCH, 1, ((REF, 0),)))


def test_a_task_page_names_the_commits_ahead_of_its_machine(machine, server):
    machine.tracker.add(1)
    lease(machine.state, "beta", ahead=2)
    headers = {"host": f"127.0.0.1:{server.local_port}", "authorization": f"Bearer {server.token}"}
    status, _, content = api.route("local", "GET", "/api/task", {"ref": REF}, headers, b"")
    assert status == 200 and json.loads(content)["ahead"] == {"count": 2, "as_of": "2026-12-01T10:00:00+00:00"}
