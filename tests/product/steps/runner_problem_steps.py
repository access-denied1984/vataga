"""Steps of the `@task-1472` scenario of `product/**/service-down.feature`: a problem of a runner on its hub.

beta is a runner's daemon over a state of its own and alpha the hub's daemon (`HubWorld`); beta's report reaches the hub as the body of a
poll of the hub's route."""
import json
from datetime import datetime, timezone
from types import SimpleNamespace

from pytest_bdd import given, parsers, then, when

from tests.dispatch.hub_world import HubWorld
from tests.product.core_driver import QuietDoor
from vataga.dispatch.adapters import serve
from vataga.engine import api, daemon, holds
from vataga.engine.fleet import routes
from vataga.engine.journal import Journal

PROVIDER = "claude"


@given(parsers.parse('a hub and a runner "beta" whose provider refuses its login'))
def _hub_and_runner(scene):
    hub = scene.hub = HubWorld(scene.tmp / "hub")
    folder = scene.tmp / "beta"
    folder.mkdir(parents=True)
    (folder / "machine.toml").write_text("")
    (folder / "engine.toml").write_text('[machine]\nname = "beta"\n[hub]\nurl = "http://127.0.0.1:1"\n'
                                        '[repositories.app]\nengine = "new"\ncore = "pull"\n')
    (folder / "fleet.toml").write_text('[repositories.app]\ntracker = "fake:app"\ncode_host = "github"\nbase = "main"\n')      # what the hub sends
    state = folder / "state"
    scene.runner = daemon.Daemon(folder / "machine.toml", state=state, log=lambda text: None, clock=lambda: hub.now,
                                 connect=lambda loaded, repository: SimpleNamespace(loaded=loaded, repository=repository, state=state, workflow=None,
                                                                                    now=lambda: datetime.now(timezone.utc)))
    scene.beta_core = serve.Core(folder / "machine.toml", state=state, connect=scene.runner.connect, log=lambda text: None, clock=lambda: hub.now,
                                 checkout=SimpleNamespace(head=lambda: None), remote=lambda what, body: (200, {}))
    holds.hold(state, scene.runner.loaded, f"{PROVIDER}:sonnet", {"kind": "auth", "detail": "401"}, "h1", datetime.now(timezone.utc))
    scene.alpha = serve.Core(hub.machine, state=hub.state, log=lambda text: None, clock=lambda: hub.now, checkout=SimpleNamespace(head=lambda: None))
    scene.alpha.door = QuietDoor(scene.alpha)


@when('a task of "beta" waits for that provider')
def _task_waits(scene):
    beta, hub = scene.runner, scene.hub
    Journal("app", 1, beta.state).append({"waiting": "work", "waiting_for": "pool", "held_models": [f"{PROVIDER}:sonnet"],
                                          "reason": "held", "source": "engine"})
    scene.beta_core.start()
    scene.beta_core.watch_holds(hub.now)
    beta.fleet.publish(beta)
    hub.polled(machine="beta")
    body = {**beta.fleet.snapshot, "term": None, "runner_epoch": beta.fleet.epoch, "poll_seq": 1}
    headers = {":machine": "beta", ":machine_sha256": "synthetic-beta"}       # the token of the row `polled` made
    status, answer = routes.HUB_ROUTES[("POST", "/api/hub/poll")](hub.server, {}, headers, json.dumps(body).encode())
    assert status == 200, answer
    scene.alpha.show_problems(hub.now)


@then("the page of the hub shows 1 row for that provider")
def _one_row(scene):
    status, rows = api.ROUTES[("GET", "/api/problems")](SimpleNamespace(daemon=scene.alpha), {}, {}, b"")
    assert status == 200
    assert [(row["name"], row["waiting"]) for row in rows] == [(PROVIDER, ["app#1"])], rows
