"""The Machines switch (S1): `PUT /api/machines/{m}/repositories/{r}` edits `repositories.<r>.on` on the hub."""
from tests.engine.fleet_test_ports import start_hub
import json
import tomllib
from urllib.parse import quote

import pytest

from tests.engine.test_daemon import Machine, REPOSITORY, settle
from vataga import cli
from vataga.engine import api, machine_file
from vataga.engine.fleet import store


@pytest.fixture
def machine(tmp_path, monkeypatch):
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    found = Machine(tmp_path)
    found.hub = f'[machine]\nname = "alpha"\n[api]\ntoken_file = "{tmp_path / "api.token"}"\n[hub]\nport = 1\n[queue]\nparallel = 2\n'
    found.set(found.hub)
    return found


@pytest.fixture
def server(machine):
    for name in ("alpha", "beta"):
        store.save_machine(machine.state, store.Machine(name, f"synthetic-{name}", store.now_text(), None, hub=name == "alpha"))
    daemon = machine.daemon()
    found = api.Server(daemon, daemon.loaded, ports=(0, 0))
    start_hub(found)
    yield found
    found.stop()


def allow(machine, server, lines):
    """`lines` go into the repository's table."""
    machine.set(lines + machine.hub)
    server.daemon.reload(force=True)


def version(machine):
    return machine_file.read(machine.root / "engine.toml")[1]


def on(machine):
    return tomllib.loads((machine.root / "engine.toml").read_text())["repositories"][REPOSITORY].get("on")


def switch(server, machine, name, wanted, expected=None, repository=REPOSITORY, listener="local", body=None):
    path = f"/api/machines/{name}/repositories/{quote(repository, safe='')}"
    given = {"on": wanted, "version": expected or version(machine)} if body is None else body
    headers = {"host": f"127.0.0.1:{server.local_port}", "authorization": f"Bearer {server.token}"}
    status, _, content = api.route(listener, "PUT", path, {}, headers, json.dumps(given).encode())
    return status, json.loads(content)


def test_on_and_off_round_trip(machine, server):
    allow(machine, server, 'core = "pull"\nmachines = ["alpha", "beta"]\n')
    status, row = switch(server, machine, "beta", True)
    assert status == 200 and row["name"] == "beta" and row["repositories"][REPOSITORY] == {"may": True, "on": True}
    assert on(machine) == ["alpha", "beta"]         # the hub was on while `on` was unset, and stays on
    status, row = switch(server, machine, "beta", False)
    assert status == 200 and row["repositories"][REPOSITORY] == {"may": True, "on": False}
    assert on(machine) == ["alpha"]
    assert switch(server, machine, "alpha", False)[0] == 200 and on(machine) == []
    assert switch(server, machine, "alpha", True)[0] == 200 and on(machine) == ["alpha"]


def test_a_runner_is_not_switched_on_for_a_repository_that_is_not_pulled(machine, server):
    allow(machine, server, 'machines = ["alpha", "beta"]\n')
    status, found = switch(server, machine, "beta", True)
    assert status == 400 and 'core = "pull"' in found["error"] and on(machine) is None


def test_a_repository_name_with_a_slash_is_url_encoded(machine, server):
    machine.set(machine.hub + '[repositories."acme/app.example"]\ntracker = "github:acme/app"\n')
    server.daemon.reload(force=True)
    status, row = switch(server, machine, "alpha", False, repository="acme/app.example")
    assert status == 200, row
    assert row["repositories"]["acme/app.example"] == {"may": True, "on": False}
    found = tomllib.loads((machine.root / "engine.toml").read_text())["repositories"]
    assert found["acme/app.example"]["on"] == [] and "on" not in found[REPOSITORY]


def test_switching_twice_lists_a_machine_once(machine, server):
    assert switch(server, machine, "alpha", True)[0] == 200
    assert switch(server, machine, "alpha", True)[0] == 200
    assert on(machine) == ["alpha"]


def test_the_answer_is_the_row_of_get_machines(machine, server):
    row = switch(server, machine, "alpha", False)[1]
    headers = {"host": f"127.0.0.1:{server.local_port}", "authorization": f"Bearer {server.token}"}
    rows = json.loads(api.route("local", "GET", "/api/machines", {}, headers, b"")[2])
    assert row == next(one for one in rows if one["name"] == "alpha")


def test_a_machine_outside_machines_is_refused(machine, server):
    before = version(machine)
    status, found = switch(server, machine, "beta", True)      # `machines` unset: the hub only
    assert status == 409 and found["error"] == f"beta may not run {REPOSITORY}"
    assert version(machine) == before


def test_a_stale_version_is_refused(machine, server):
    before = version(machine)
    status, found = switch(server, machine, "alpha", False, expected="0" * 64)
    assert status == 409 and found == {"error": "settings changed", "version": before}
    assert version(machine) == before


def test_unknown_names_and_bad_bodies(machine, server):
    allow(machine, server, 'machines = ["alpha", "gamma"]\n')
    assert switch(server, machine, "alpha", True, repository="acme/none")[0] == 404
    assert switch(server, machine, "gamma", True)[0] == 404        # permitted, never joined
    for body in ({}, {"on": "yes", "version": version(machine)}, {"on": True}, []):
        assert switch(server, machine, "alpha", True, body=body)[0] == 400, body
    assert on(machine) is None


def test_the_listener_must_be_allowed_to_edit_settings(machine, server):
    allow(machine, server, "")
    machine.set(machine.hub + '[web]\nsettings_edit = ["public"]\n')
    server.daemon.reload(force=True)
    assert switch(server, machine, "alpha", False)[0] == 403
    assert on(machine) is None


def test_the_next_placement_follows_and_a_running_task_keeps_running(machine, server):
    machine.tracker.add(1)
    daemon = machine.core()
    server.daemon.reload(force=True)        # the core keeps the repository: its settings say so now
    machine.time += 1000                    # a hub's store made anew grants nothing until the leases of an earlier one are over
    settle(daemon)
    assert machine.calls == [1]
    assert switch(server, machine, "alpha", False)[0] == 200
    machine.tracker.add(2)
    machine.finish(1)
    machine.time += 1000
    settle(daemon)
    assert set(machine.calls) == {1}                # task 1 is stepped on, task 2 is not placed
    assert [e["step"] for e in machine.journal(1).read() if "step" in e] == ["worker"]
    assert switch(server, machine, "alpha", True)[0] == 200
    machine.time += 1000
    settle(daemon)
    assert 2 in machine.calls


@pytest.mark.parametrize("word, wanted", [("off", []), ("on", ["alpha"])])
def test_the_command_switches_through_the_local_api(machine, server, capsys, word, wanted):
    machine.set(machine.hub.replace("[api]\n", f"[api]\nport = {server.local_port}\n"))
    assert cli.main(["--config", str(machine.machine), "machine", "switch", "alpha", REPOSITORY, word]) == 0
    assert on(machine) == wanted and f"is {word}" in capsys.readouterr().out


def test_the_command_reports_a_refusal(machine, server, capsys):
    machine.set(machine.hub.replace("[api]\n", f"[api]\nport = {server.local_port}\n"))
    assert cli.main(["--config", str(machine.machine), "machine", "switch", "beta", REPOSITORY, "on"]) == 1
    assert "beta may not run" in capsys.readouterr().err


def test_the_command_names_a_refused_listener(machine, server, capsys):
    text = machine.hub.replace("[api]\n", f"[api]\nport = {server.local_port}\n") + '[web]\nsettings_edit = ["public"]\n'
    machine.set(text)
    server.daemon.reload(force=True)
    assert cli.main(["--config", str(machine.machine), "machine", "switch", "alpha", REPOSITORY, "on"]) == 1
    assert "settings are not edited from the local listener" in capsys.readouterr().err
