"""Steps of the `@task-1295` scenarios of `product/intake/cache.feature` and `product/dispatch/core.feature`: a delivery or an adapter's change
only writes an event, and a pass comes on its interval.

The world is the one of `core_steps.py` (`tests/product/update_world.py`): a real `Daemon` and a real `Core` over a fake repository, the clock the
test's. A delivery goes through `api.hook`, the route of the public listener; the core's turns are called one part at a time (`run_passes`,
`read_changes`), so a test never waits for a clock.
"""
import dataclasses
import hashlib
import hmac
import json
from concurrent.futures import wait
from pathlib import Path
from types import SimpleNamespace

from pytest_bdd import given, parsers, then, when

from vataga.engine import api, bridge, webhooks
from vataga.engine.ports import Pr
from vataga.intake.domain.cache import Key
from tests.product.steps.core_steps import idle, ready_now
from tests.product.update_world import UpdateWorld

FIXTURES = Path(__file__).parents[2] / "engine" / "fixtures" / "github" / "hooks"
BRANCH = "feat/sp-1/the-task"
PR = Pr(7, "open", "c0ffee", "main", BRANCH)
QUEUE = Key("tracker", "queue", (), "alpha")


def slug_alpha(monkeypatch):
    """The repository `alpha` is `acme/alpha` on the code host, whatever its tracker says."""
    found = dataclasses.replace(webhooks.PROVIDERS["github"], slug_of=lambda loaded, repository: f"acme/{repository}")
    monkeypatch.setitem(webhooks.PROVIDERS, "github", found)


def hooked_world(scene, monkeypatch, on=True):
    """A pulled alpha whose code host is GitHub (its webhook `on` or off), task 1 found by the core and waiting for an event."""
    slug_alpha(monkeypatch)
    extra = 'code_host = "github"\n' + ('webhooks.github = true\n' if on else '')
    world = scene.update = UpdateWorld(scene.tmp, repositories=("alpha",), pulled=("alpha",), fake=idle, tap=True, poll_interval=60, repository_extra=extra,
                                       engine_extra=f'[webhooks]\nsecret_file = "{scene.tmp / "hook.secret"}"\n')
    settle(world)
    return world


def known(world):
    return {reference for reference, *_ in world.core.store.refs("alpha")}


def settle(world, limit=40):
    """Turns of the core until task 1 is found and rests: no step in flight, nothing ready."""
    for _ in range(limit):
        world.advance(2)
        world.core.tick()
        wait([*world.core.passing.values(), *(flight.future for flight in world.core.flights.values())], timeout=10)
        if "alpha#1" in known(world) and not world.in_flight("alpha#1") and not ready_now(world):
            return
    raise AssertionError("task 1 did not come to rest")


def passes(world):
    """The core's passes that are due run, and are harvested."""
    world.core.run_passes(world.clock())
    wait(list(world.core.passing.values()), timeout=10)
    world.core.run_passes(world.clock())


def delivery(world, event, change):
    """`change(payload)` on the recorded delivery `event` of `acme/alpha`, signed as GitHub signs it, through the API's route: `(status, requests made)`."""
    found = json.loads((FIXTURES / f"{event}.json").read_text())
    payload = found["payload"]
    payload["repository"]["full_name"] = "acme/alpha"
    change(payload)
    body = json.dumps(payload).encode()
    secret = webhooks.secret(world.daemon.loaded)
    headers = {"x-github-event": event, "x-github-delivery": f"d-{len(world.calls)}-{event}",
               "x-hub-signature-256": "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()}
    before = len(world.calls)
    status, _, _ = api.hook(SimpleNamespace(loaded=world.daemon.loaded, daemon=world.daemon), "github", headers, body)
    return status, world.calls[before:]


def seed_pr(world):
    """The cache holds the pull request of task 1's branch, which task 1 read."""
    store = world.core.intake.store
    key = Key("host", "pr_for_branch", (BRANCH,), "alpha")
    store.put(key, "github", PR, None, world.clock())
    store.add_reader(key, "alpha#1")
    return key


# ---- a delivery is answered at once and read later

@given(parsers.re(r"the webhook of alpha is (?P<state>on|off)"))
def _webhook(scene, monkeypatch, state):
    cw = getattr(scene, "cw", None)
    if cw is not None:       # the scenario of the cache, which reads the setting of its own engine
        assert not cw.engine.loaded.repository_value(cw.engine.repository, "webhooks.github")
        return
    scene.hook = state
    hooked_world(scene, monkeypatch, state == "on")


@when(parsers.parse('a delivery "pull_request" of alpha for task 1\'s pull request comes'))
def _pr_delivery(scene):
    world = scene.update
    scene.key = seed_pr(world)

    def change(payload):
        payload["number"] = payload["pull_request"]["number"] = PR.number
        payload["pull_request"]["head"]["ref"] = BRANCH
    scene.status, scene.requests = delivery(world, "pull_request", change)


@then("it is answered 204")
def _answered(scene):
    assert scene.status == 204


@then("no request was made while it was answered")
def _no_request_made(scene):
    assert scene.requests == []


@then("the cache holds task 1's pull request as stale")
def _pr_stale(scene):
    assert scene.update.core.intake.store.entry(scene.key).stale


# ---- a delivery about a new task brings the pass forward

@given("the webhook of alpha is on and its last pass was a minute ago")
def _last_pass(scene, monkeypatch):
    world = hooked_world(scene, monkeypatch)
    passes(world)
    store = world.core.intake.store
    assert store.entry(QUEUE) is not None and not store.entry(QUEUE).stale
    world.advance(60)
    passes(world)
    assert "alpha#5" not in known(world)       # the pass is not due: the interval of a webhook is 900 seconds


@when(parsers.parse('a delivery "issues" opens task 5 of alpha in the queue'))
def _issue_opened(scene):
    world = scene.update
    world.world.states[5], world.world.labels[5] = "open", "queue"
    tracker = world.engines["alpha"].tracker
    tracker.queue_candidates = lambda: [tracker.task(number) for number in sorted(world.world.labels)
                                        if world.world.states.get(number) == "open" and world.world.labels[number] == "queue"]

    def change(payload):
        payload["action"] = "opened"
        payload["issue"]["number"] = 5
    scene.status, scene.requests = delivery(world, "issues", change)


@then("the queue list of alpha is stale")
def _queue_stale(scene):
    assert scene.update.core.intake.store.entry(QUEUE).stale


@then("the next pass of alpha comes at once and finds task 5")
def _pass_finds(scene):
    world = scene.update
    passes(world)
    assert "alpha#5" in known(world)


# ---- an adapter's change is an event like a webhook

@given("the tracker of alpha is a process adapter")
def _process_adapter(scene, monkeypatch):
    world = hooked_world(scene, monkeypatch)
    store = world.core.intake.store
    scene.key = Key("tracker", "task", (3,), "alpha")
    store.put(scene.key, "fake", world.engines["alpha"].tracker.task(3), None, world.clock())
    store.add_reader(scene.key, "alpha#3")
    with world.core.store.transaction() as tx:
        tx.put_ref("alpha#3", "alpha", "task", False)


@when("the adapter says task 3 of alpha changed")
def _adapter_changed(scene, monkeypatch):
    world = scene.update
    process = SimpleNamespace(name="deploy", repository="alpha")
    monkeypatch.setattr(bridge, "take_changes", lambda: [(process, {"refs": ["alpha#3"]})])
    world.core.read_changes(world.clock())


@then("the cache holds task 3 as stale")
def _task_3_stale(scene):
    assert scene.update.core.intake.store.entry(scene.key).stale


@then("task 3 is ready")
def _task_3_ready(scene):
    assert "alpha#3" in ready_now(scene.update)


# ---- the interval of a pass follows the webhook

@when("no event comes for an hour")
def _an_hour(scene):
    world, core = scene.update, scene.update.core
    scene.times, found = [], core.discover
    core.discover = lambda engine: (scene.times.append(world.clock()), found(engine))[1]
    for _ in range(120):
        passes(world)
        world.advance(30)


@then(parsers.parse("the pass of alpha's tracker came every {seconds:d} seconds"))
def _every(scene, seconds):
    gaps = {later - earlier for earlier, later in zip(scene.times, scene.times[1:])}
    assert len(scene.times) > 2 and gaps == {float(seconds)}, scene.times


# ---- a delivery of a pulled repository reaching the daemon

@when(parsers.parse('a delivery "issues" of alpha for task 1 reaches the API'))
def _reaches(scene):
    scene.calls_before = len(scene.update.calls)

    def change(payload):
        payload["issue"]["number"] = 1
    scene.status, scene.requests = delivery(scene.update, "issues", change)


@then("the API answers 204")
def _api_answers(scene):
    assert scene.status == 204


@then(parsers.parse('the core\'s store holds a "hook" event of task 1 of alpha'))
def _hook_event(scene):
    assert [body for *_, body in scene.update.core.store.events("alpha#1", "hook")] != []


@then("the API made no request for alpha")
def _daemon_no_request(scene):
    # the calls made while the request was answered are the API's: those the core made by itself came before and after
    assert [call for call in scene.requests if call[1] == "alpha"] == []
