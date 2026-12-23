"""Steps of the fleet features, over the hub's runner listener and the owner's machine routes."""
import json
from datetime import datetime, timezone
from types import SimpleNamespace

from pytest_bdd import given, parsers, then, when

from tests.ports import free_port
from vataga import shipped
from vataga.engine import api, settings
from vataga.engine.fleet import store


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


@given("beta holds the lease of a task")
def _beta_leased(scene):
    scene.machine.tracker.add(1)
    scene.daemon = scene.machine.daemon()
    scene.daemon.tick()
    assert store.leases(scene.machine.state)[scene.hub_tests.REF].machine == "beta"


@when('the owner runs "vataga machine move" for the task')
def _runs_move(scene):
    from vataga import cli
    try:
        scene.exit = cli.main(["--config", str(scene.machine.machine), "machine", "move", scene.hub_tests.REF, "alpha"])
    except SystemExit as error:
        scene.exit = error.code


@then("there is no such command")
def _no_command(scene):
    from vataga.engine import api
    assert scene.exit == 2 and ("POST", "/api/task/move") not in api.ROUTES


@then("beta still holds the lease of the task")
def _still_beta(scene):
    assert store.leases(scene.machine.state)[scene.hub_tests.REF].machine == "beta"


# The former hub: alpha is a daemon of its own in a separate process, beta is the promoted hub in this one

def start_former(scene, request):
    import os
    import subprocess
    import sys
    import time
    from tests.engine import former_hub_support as back
    scene.back = back
    scene.alpha = scene.tmp / "alpha"
    back.old_hub(scene.alpha, back.free_port())
    process = subprocess.Popen([sys.executable, str(back.HERE / "former_hub_daemon.py"), str(scene.alpha)], stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, env={**os.environ, "PYTHONPATH": str(back.HERE.parent.parent)})
    request.addfinalizer(lambda: process.poll() is None and process.kill())
    port = scene.alpha / "port"
    for _ in range(200):
        if port.exists() and port.read_text():
            break
        time.sleep(0.05)
    scene.process = process
    scene.alpha_url = f"http://127.0.0.1:{port.read_text()}"


def stop_former(scene):
    (scene.alpha / "stop").write_text("")
    scene.process.communicate(timeout=20)
    return (scene.alpha / "exit-code").read_text()


@given("beta was promoted to hub while the hub alpha was gone")
def _promoted(scene, request):
    start_former(scene, request)
    scene.hub_beta, scene.beta_state, scene.beta_daemon = scene.back.promoted(scene.tmp / "beta", scene.alpha_url)


@when("alpha answers again")
def _answers(scene):
    import time
    scene.hub_beta.tell_former(scene.beta_daemon)
    deadline = time.monotonic() + 20
    while store.term(scene.alpha / "state") != (4, "beta"):
        assert time.monotonic() < deadline, "alpha did not receive beta's term before the deadline"
        time.sleep(0.05)
    scene.hub_beta.notice.join(max(0, deadline - time.monotonic()))
    assert not scene.hub_beta.notice.is_alive(), "beta did not finish the term notice before the deadline"
    back = scene.back
    scene.redirect = back.call(scene.alpha_url, "poll", back.TOKEN["gamma"], {"machine": "gamma", "term": [3, "alpha"]})
    scene.exit_code = stop_former(scene)


@then("beta tells alpha its term and its URL with its own machine token until alpha answers")
def _told(scene):
    from vataga.engine.fleet import hub as hub_
    assert scene.exit_code == "75"
    assert store.term(scene.alpha / "state") == (4, "beta")
    assert not (store.folder(scene.beta_state) / hub_.FORMER_FILE).exists()


@then("alpha keeps the settings only a hub decides in fleet/former-hub-<stamp>.toml, never over an earlier file")
def _kept(scene):
    import tomllib
    saved = sorted((scene.alpha / "fleet").glob("former-hub-*.toml"))
    assert len(saved) == 1 and tomllib.loads(saved[0].read_text()) == {"hub": {"lease_ttl": 77}}


@then("alpha points hub.url at beta, keeps hub.port and restarts as a runner with its own token")
def _runner(scene):
    import tomllib
    engine = tomllib.loads((scene.alpha / "engine.toml").read_text())
    assert engine["hub"]["url"] == "https://beta.example:2" and engine["hub"]["port"] > 0 and "lease_ttl" not in engine["hub"]
    assert scene.exit_code == "75"


@then("the runners of alpha that poll it are redirected to beta by its 409 answers")
def _redirected(scene):
    assert scene.redirect == (409, {"term": [4, "beta"], "hub_url": "https://beta.example:2"})


@given("a hub holds a term")
def _holds(scene, request):
    start_former(scene, request)


@when("a machine tells it an equal or a lower term")
def _lower(scene):
    back = scene.back
    scene.answers = [back.call(scene.alpha_url, "term", back.TOKEN["beta"], {"term": list(term), "hub_url": "https://beta.example:2"})
                     for term in ((3, "alpha"), (2, "zed"))]
    scene.exit_code = stop_former(scene)


@then("the hub answers 409 with its term and stays a hub")
def _refused(scene):
    assert scene.answers == [(409, {"term": [3, "alpha"]})] * 2 and scene.exit_code == "None"
