"""Steps of the fleet features, over the hub's runner listener and the owner's machine routes."""
import json
import socket
from datetime import datetime, timezone
from types import SimpleNamespace

from pytest_bdd import given, parsers, then, when

from vataga import shipped
from vataga.engine import api, settings
from vataga.engine.fleet import store


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def hub_of(scene, monkeypatch):
    folder = scene.tmp
    folder.mkdir(parents=True, exist_ok=True)
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    (folder / "engine.toml").write_text(f'[machine]\nname = "alpha"\n[api]\ntoken_file = "{folder / "api.token"}"\n[hub]\nport = {free_port()}\n')
    loaded = settings.load(None, machine_file=folder / "machine.toml", shipped=shipped.DIR)
    server = api.Server(SimpleNamespace(state=folder / "state"), loaded, ports=(0, 0))
    server.start()
    return server


def ask(server, listener, method, path, body=None, headers=None):
    status, _, content = api.route(listener, method, path, {}, headers or {}, json.dumps(body or {}).encode())
    return status, json.loads(content)


@given("the hub has a join code")
def _hub_with_code(scene, monkeypatch, request):
    scene.hub = hub_of(scene, monkeypatch)
    request.addfinalizer(scene.hub.stop)
    scene.code = store.make_code(scene.hub.state, 600, datetime.now(timezone.utc))


@when(parsers.parse("a machine named {name} joins with the code"))
def _joins(scene, name):
    scene.joined = ask(scene.hub, "hub", "POST", "/api/hub/join", {"code": scene.code, "machine": name})


@then(parsers.parse("the hub gives {name} its token"))
def _token(scene, name):
    status, body = scene.joined
    assert status == 200 and store.by_token(scene.hub.state, body["token"]).name == name


@then(parsers.parse("the hub lists the machines {first} and {second}"))
def _lists(scene, first, second):
    headers = {"host": f"127.0.0.1:{scene.hub.local_port}", "authorization": f"Bearer {scene.hub.token}"}
    status, rows = ask(scene.hub, "local", "GET", "/api/machines", headers=headers)
    assert status == 200 and [row["name"] for row in rows] == [first, second]


@then("the code does not let another machine join")
def _spent(scene):
    assert ask(scene.hub, "hub", "POST", "/api/hub/join", {"code": scene.code, "machine": "gamma"})[0] == 403


# Placement: the hub's daemon over a fake runner that speaks the poll protocol

@given("the hub and the runner beta are on for a repository")
def _placement_world(scene, monkeypatch):
    from tests.engine import test_fleet_hub as hub
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    scene.hub_tests = hub
    scene.tmp.mkdir(parents=True, exist_ok=True)
    scene.machine = hub.Machine(scene.tmp, 'machines = ["alpha", "beta"]\non = ["beta"]\n' + hub.HUB)
    scene.runner = hub.FakeRunner(scene.machine)
    scene.runner.poll()


@when("a task of the repository is queued")
def _queued(scene):
    scene.machine.tracker.add(1)
    scene.daemon = scene.machine.daemon()
    scene.daemon.tick()


@then("the hub sends beta one start with the lease of the task")
def _one_start(scene):
    hub = scene.hub_tests
    lease = store.leases(scene.machine.state)[hub.REF]
    sent = hub.starts(scene.machine)
    assert lease.machine == "beta" and scene.machine.calls == []
    assert [args["lease"] for _, args in sent] == [{"id": lease.id, "seq": lease.seq}]
    scene.daemon.tick()
    assert len(hub.starts(scene.machine)) == 1


@then("later wakes of the task are sent to beta as wakes")
def _wakes(scene):
    hub = scene.hub_tests
    scene.runner.leases = [hub.REF]
    scene.runner.poll()
    scene.daemon.wake(hub.REF, "webhook push")
    scene.daemon.tick()
    assert [kind for kind, _ in hub.kinds(scene.machine)] == ["wake"]


@then("a repository only the hub is on for keeps its task on the hub")
def _exclusive(scene):
    hub = scene.hub_tests
    scene.machine.set('machines = ["alpha"]\non = ["alpha"]\n' + hub.HUB)
    scene.machine.tracker.add(2)
    scene.daemon = scene.machine.daemon()
    scene.daemon.tick()
    assert store.leases(scene.machine.state)["demo#2"].machine == "alpha" and 2 in scene.machine.calls


@then("a runner with no model for a role is named as the reason the task waits")
def _no_model(scene):
    hub = scene.hub_tests
    scene.machine.set('machines = ["beta"]\non = ["beta"]\n' + hub.HUB)
    scene.runner.caps = {**hub.CAPS, "providers": {}}
    scene.runner.poll()
    scene.machine.tracker.add(3)
    scene.daemon = scene.machine.daemon()
    scene.daemon.tick()
    assert "beta no model for role" in scene.daemon.fleet_waits["demo#3"]
