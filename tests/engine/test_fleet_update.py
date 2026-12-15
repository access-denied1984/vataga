"""The owner updates a machine (U1): `POST /api/machines/{m}/update` sends `update <commit>` only when the hub's commit passed its checks."""
import json

import pytest

from tests.engine.test_daemon import Machine, REPOSITORY
from tests.engine.test_fleet_join import free_port
from vataga import cli
from vataga.engine import api
from vataga.engine.fleet import channel, store



@pytest.fixture
def machine(tmp_path, monkeypatch):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    found = Machine(tmp_path)
    found.hub = (f'machines = ["alpha", "beta"]\n[machine]\nname = "alpha"\n[api]\ntoken_file = "{tmp_path / "api.token"}"\n'
                 f'[hub]\nport = {free_port()}\n[daemon]\ncode_repository = "{REPOSITORY}"\n')
    found.set(found.hub)
    return found


def serve(machine):
    store.save_machine(machine.state, store.Machine("alpha", "synthetic-alpha", store.now_text(), store.now_text(), hub=True))
    store.save_machine(machine.state, store.Machine("beta", "synthetic-beta", store.now_text(), store.now_text()))
    daemon = machine.daemon()
    daemon.fleet.start(daemon)
    found = api.Server(daemon, daemon.loaded, ports=(0, 0))
    found.start()
    return found


@pytest.fixture
def server(machine):
    found = serve(machine)
    yield found
    found.stop()
    found.daemon.fleet.stop()


def commit_of(machine):
    """The hub's own commit: its row, which the start of the daemon refreshes from the checkout."""
    return store.machines(machine.state)["alpha"].commit


def update(server, name="beta"):
    headers = {"host": f"127.0.0.1:{server.local_port}", "authorization": f"Bearer {server.token}"}
    status, _, content = api.route("local", "POST", f"/api/machines/{name}/update", {}, headers, b"{}")
    return status, json.loads(content)


def queued(state, name="beta"):
    return [(command.kind, command.args) for command in store.pending(state, name)]


def online(server, monkeypatch, value=True):
    monkeypatch.setattr(channel, "online", lambda row, loaded: value)


def test_passed_checks_enqueue_update(machine, server, monkeypatch):
    online(server, monkeypatch)
    machine.host.checks = lambda head: "passed" if head == commit_of(machine) else "none"
    status, body = update(server)
    assert status == 202 and queued(machine.state) == [("update", {"commit": commit_of(machine)})]
    assert body == {"command": store.pending(machine.state, "beta")[0].id}


@pytest.mark.parametrize("state", ["failed", "pending", "none"])
def test_unpassed_checks_are_refused(machine, server, monkeypatch, state):
    online(server, monkeypatch)
    machine.host.checks = lambda head: state
    assert update(server) == (409, {"error": f"checks of {commit_of(machine)} are {state}"})
    assert queued(machine.state) == []


def test_unreadable_checks_are_refused(machine, server, monkeypatch):
    online(server, monkeypatch)

    def broken(head):
        raise RuntimeError("synthetic outage")
    machine.host.checks = broken
    status, body = update(server)
    assert status == 409 and body["error"].startswith(f"checks of {commit_of(machine)} are unreadable") and queued(machine.state) == []


def test_offline_is_refused(machine, server, monkeypatch):
    online(server, monkeypatch, False)
    machine.host.checks = lambda head: "passed"
    assert update(server)[0] == 409 and queued(machine.state) == []


def test_unknown_machine_is_404(server):
    assert update(server, "nobody")[0] == 404


def test_checks_are_not_read_when_the_setting_is_off(machine, monkeypatch):
    machine.set(machine.hub.replace("[hub]\n", "[hub]\nupdate_requires_checks = false\n"))
    found = serve(machine)
    try:
        online(found, monkeypatch)
        machine.host.checks = lambda head: "failed"
        assert update(found)[0] == 202 and queued(machine.state) == [("update", {"commit": commit_of(machine)})]
    finally:
        found.stop()
        found.daemon.fleet.stop()


def test_cli_posts_update(monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(api, "ask_local", lambda loaded, path, body=None, method=None: calls.append((path, body, method)) or {"command": "abc"})
    assert cli.main(["machine", "update", "beta"]) == 0
    assert calls == [("/api/machines/beta/update", {}, None)]
