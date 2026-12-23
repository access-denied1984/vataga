"""`POST /api/providers/{p}/stop-runs` (C11): the runs on a managed provider are given back; on a hub a provider only a runner declares
is relayed to that machine as `provider.stop`."""
import dataclasses
import json
from types import SimpleNamespace

import pytest

from vataga import shipped
from vataga.dispatch.adapters import front
from vataga.engine import api, daemon, settings
from vataga.engine.fleet import channel, store
from vataga.engine.journal import Journal
from tests.engine.test_api_reads import providers_server
from tests.engine.test_fleet_relay import heard, serve, world  # noqa: F401  (the fixture)

MANAGED = '[providers.{}]\nkind = "local"\nruntime = "system"\nmodels = ["m"]\nmodel_path = "x.gguf"\nwindow = 5\n'
MACHINE = MANAGED.format("box") + '[providers.far]\nkind = "local"\nurl = "http://127.0.0.1:9"\nmodels = ["m"]\n'
STARTED = {"started": "worker", "handle": "h1", "runs": "agent", "model": "box:m"}
PATH = "/api/providers/{p}/stop-runs"


def stop(server, name):
    return api.ROUTES[("POST", PATH)](server, {}, {":name": name}, b"")


def local(tmp_path, monkeypatch):
    server = providers_server(tmp_path, monkeypatch)
    (tmp_path / "engine.toml").write_text(MACHINE)
    server.loaded = settings.load(None, tmp_path / "machine.toml", shipped=shipped.DIR)
    return server


def test_stop_runs_200_lists_refs(tmp_path, monkeypatch):
    server = local(tmp_path, monkeypatch)
    Journal("a/b", "1", server.daemon.state).append(STARTED)
    Journal("a/b", "2", server.daemon.state).append({**STARTED, "model": "claude:sonnet"})
    assert stop(server, "box") == (200, {"stopped": ["a/b#1"]})
    assert stop(server, "box") == (200, {"stopped": []})        # already releasing: not written twice


def test_stop_runs_404_unknown(tmp_path, monkeypatch):
    assert stop(local(tmp_path, monkeypatch), "ghost") == (404, {"error": "no provider ghost"})


@pytest.mark.parametrize("name", ["far", "claude"])
def test_stop_runs_409_not_managed(tmp_path, monkeypatch, name):
    assert stop(local(tmp_path, monkeypatch), name) == (409, {"error": f"{name} is not a managed provider"})


def declare(world, *machines):
    """The hub knows `laptop` from the capabilities of `machines`; the runner `beta` declares it as a managed provider."""
    world.runner.machine.engine_file.write_text(world.runner.machine.engine_file.read_text() + MANAGED.format("laptop"))
    for name in machines:
        row = store.machines(world.hub.state).get(name) or store.Machine(name, "digest", store.now_text(), None)
        store.save_machine(world.hub.state, dataclasses.replace(row, capabilities={"providers": {"laptop": {"kind": "local", "models": ["m"]}}}))


def test_stop_runs_relayed_on_hub_for_runner_only_provider(world):
    assert "laptop" not in world.server.loaded.names("providers")
    heard(world)
    declare(world, "beta")
    daemon = world.runner.daemon()
    Journal("a/b", "7", world.runner.machine.state).append({**STARTED, "model": "laptop:m"})
    thread = serve(world, daemon)
    try:
        assert stop(world.server, "laptop") == (200, {"stopped": ["a/b#7"]})
    finally:
        thread.join()
    [entry] = [e for e in Journal("a/b", "7", world.runner.machine.state).read() if "releasing" in e]
    assert entry["reason"] == "paused by the owner"


def test_stop_runs_relays_provider_stop_command(world):
    heard(world)
    declare(world, "beta")
    world.monkeypatch.setattr(world.server.loaded, "value", lambda path, original=world.server.loaded.value: 0 if path == "hub.relay_wait" else original(path))
    status, body = stop(world.server, "laptop")
    command, = store.pending(world.hub.state, "beta")
    assert (status, body) == (202, {"command": command.id, "state": "sent"})
    assert (command.kind, command.args) == ("provider.stop", {"provider": "laptop"})


def test_stop_runs_machine_offline_409(world):
    declare(world, "beta")
    assert stop(world.server, "laptop") == (409, {"error": "beta offline"})
    assert store.pending(world.hub.state, "beta") == []


def test_stop_runs_several_machines_409(world):
    heard(world)
    declare(world, "beta", "gamma")
    assert stop(world.server, "laptop") == (409, {"error": "laptop is on beta, gamma"})


def test_stop_runs_unknown_on_hub_404(world):
    assert stop(world.server, "ghost") == (404, {"error": "no provider ghost"})


def test_runner_refuses_a_provider_it_does_not_declare(world):
    daemon = world.runner.daemon()
    from vataga.engine.fleet import runner
    assert runner.handle_provider_stop(daemon, {"provider": "ghost"}) == ("ok", {"status": 404, "body": {"error": "no provider ghost"}})
    assert runner.handle_provider_stop(daemon, {})[0] == "refused"


def stop_on(server, name, machine):
    return api.ROUTES[("POST", PATH)](server, {"machine": machine}, {":name": name}, b"")


def test_stop_runs_with_machine_goes_to_that_machine_though_several_report_the_name(world):
    heard(world)
    declare(world, "beta", "gamma")
    world.monkeypatch.setattr(world.server.loaded, "value", lambda path, original=world.server.loaded.value: 0 if path == "hub.relay_wait" else original(path))
    status, body = stop_on(world.server, "laptop", "beta")
    command, = store.pending(world.hub.state, "beta")
    assert (status, body) == (202, {"command": command.id, "state": "sent"})
    assert (command.kind, command.args) == ("provider.stop", {"provider": "laptop"})
    assert store.pending(world.hub.state, "gamma") == []


def test_stop_runs_with_machine_skips_a_local_declaration_of_the_name(world):
    heard(world)
    declare(world, "beta")
    world.monkeypatch.setattr(world.server.loaded, "value",
                              lambda path, original=world.server.loaded.value: "local" if path == "providers.laptop.kind" else 0 if path == "hub.relay_wait" else original(path))
    status, body = stop_on(world.server, "laptop", "beta")
    command, = store.pending(world.hub.state, "beta")
    assert (status, body) == (202, {"command": command.id, "state": "sent"})


def test_stop_runs_with_machine_offline_409(world):
    declare(world, "beta")
    assert stop_on(world.server, "laptop", "beta") == (409, {"error": "beta offline"})


def test_stop_runs_with_this_machine_is_the_local_stop(tmp_path, monkeypatch):
    server = local(tmp_path, monkeypatch)
    assert stop_on(server, "box", settings.machine_name(server.loaded)) == (200, {"stopped": []})


def test_stop_runs_tells_a_pulled_repository_the_stop_event_and_writes_no_wake_file(tmp_path, monkeypatch):
    server = local(tmp_path, monkeypatch)
    monkeypatch.setattr(front, "is_pulled", lambda loaded, repository: repository == "a/b")
    Journal("a/b", "1", server.daemon.state).append(STARTED)
    assert stop(server, "box") == (200, {"stopped": ["a/b#1"]})
    reader = front.opened(server.daemon.state, server.loaded)
    try:
        assert [(kind, reference) for _, _, kind, reference, _, _ in reader.events()] == [("stop", "a/b#1")]
    finally:
        reader.close()
    assert daemon.wakes(server.daemon.state) == []


def test_stop_runs_leaves_a_daemon_served_repository_without_event_or_wake_file(tmp_path, monkeypatch):
    server = local(tmp_path, monkeypatch)
    Journal("a/b", "1", server.daemon.state).append(STARTED)
    assert stop(server, "box") == (200, {"stopped": ["a/b#1"]})
    assert daemon.wakes(server.daemon.state) == [] and not front.core_file(server.daemon.state).exists()
