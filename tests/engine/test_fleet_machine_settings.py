"""S2: `GET|PUT /api/machines/{m}/settings` reads and writes a machine's own settings through the hub."""
import json

import pytest

from tests.engine.test_fleet_relay import command_status, heard, serve, world                                   # noqa: F401 (a fixture)
from vataga.engine import api, events, machine_file, settings
from vataga.engine.fleet import channel, store

ROUTE = "/api/machines/{m}/settings"
SECRET = "synthetic-literal-secret"


def get(world, name, query=None, listener=api.LOCAL):
    return api.ROUTES[("GET", ROUTE)](world.server, query or {}, {":name": name, ":listener": listener}, b"")


def put(world, name, body, listener=api.LOCAL):
    return api.ROUTES[("PUT", ROUTE)](world.server, {}, {":name": name, ":listener": listener}, json.dumps(body).encode())


def asked(world, daemon, call):
    """`call()` on the hub while the runner `daemon` takes the command."""
    heard(world)
    thread = serve(world, daemon)
    try:
        return call()
    finally:
        thread.join()


def runner_file(world):
    return world.runner.machine.engine_file


def version_of(path):
    return machine_file.read(path)[1]


def leaf(body, path):
    return next(one for one in body["sections"] if one["path"] == path)


def test_the_route_is_reached_by_name(world):
    for method in ("GET", "PUT"):
        assert (method, ROUTE) in api.ROUTES
    assert any(template == ROUTE and pattern.fullmatch("/api/machines/beta/settings") for pattern, template in api.NAMED_ROUTES)


def test_the_hubs_own_name_is_the_local_view_and_write(world):
    world.server.events = events.Log(world.hub.state, 100)
    status, body = get(world, "alpha", {"section": "queue"})
    assert status == 200 and leaf(body, "queue.parallel")["value"] == 1
    status, body = put(world, "alpha", {"version": body["version"], "set": {"queue.parallel": 3}})
    assert status == 200 and leaf(body, "queue.parallel")["value"] == 3
    assert version_of(world.hub.engine_file) == body["version"]
    assert store.pending(world.hub.state, "beta") == []


@pytest.mark.timeout(300)   # a relayed command may take a minute under load; the hub waits up to relay_wait = 90
def test_an_own_key_is_set_on_the_runner(world):
    daemon = world.runner.daemon()
    hub_before = world.hub.engine_file.read_bytes()
    status, found = asked(world, daemon, lambda: get(world, "beta", {"section": "queue"}))
    assert status == 200 and found["section"] == "queue" and found["listener"] == "local"
    body = {"version": found["version"], "set": {"queue.parallel": 4}}
    status, written = asked(world, daemon, lambda: put(world, "beta", body))
    assert status == 200 and leaf(written, "queue.parallel")["value"] == 4
    assert daemon.loaded.value("queue.parallel") == 4
    assert settings.load(None, daemon.machine_file, shipped=daemon.loaded.shipped).value("queue.parallel") == 4
    assert world.hub.engine_file.read_bytes() == hub_before

    status, reset = asked(world, daemon, lambda: put(world, "beta", {"version": written["version"], "reset": ["queue.parallel"]}))
    assert status == 200 and leaf(reset, "queue.parallel")["layer"] == "shipped"


def test_a_stale_version_is_the_runners_409(world):
    daemon = world.runner.daemon()
    before = runner_file(world).read_bytes()
    status, body = asked(world, daemon, lambda: put(world, "beta", {"version": "old", "set": {"queue.parallel": 4}}))
    assert status == 409 and body["version"] == version_of(runner_file(world))
    assert runner_file(world).read_bytes() == before


@pytest.mark.parametrize("change", [{"set": {"queue.parallel": 4, "daemon.poll_interval": 7}},
                                    {"set": {"daemon.poll_interval": 7}}, {"reset": ["daemon.poll_interval"]}])
def test_a_fleet_key_is_refused_by_the_runner(world, change):
    assert not settings.is_own("daemon.poll_interval")
    daemon = world.runner.daemon()
    before = runner_file(world).read_bytes()
    body = {"version": version_of(runner_file(world)), **change}
    assert asked(world, daemon, lambda: put(world, "beta", body)) == (400, {"error": "daemon.poll_interval is decided by the hub"})
    assert runner_file(world).read_bytes() == before


@pytest.mark.parametrize("call", [lambda world: get(world, "beta"),
                                  lambda world: put(world, "beta", {"version": "v", "set": {"queue.parallel": 2}}),
                                  lambda world: get(world, "gamma")])
def test_offline_is_409_and_no_command_is_left(world, call):
    status, body = call(world)
    assert status == 409 and body["error"].endswith(" offline")
    assert store.pending(world.hub.state, "beta") == [] and store.pending(world.hub.state, "gamma") == []


def test_a_secret_value_of_the_runner_is_never_in_the_answer(world):
    text = runner_file(world).read_text() + f'[agents.claude.env]\nSERVICE_TOKEN = "{SECRET}"\n'
    runner_file(world).write_text(text)
    daemon = world.runner.daemon()
    assert SECRET in json.dumps(daemon.loaded.values)
    status, body = asked(world, daemon, lambda: get(world, "beta", {"section": "agents"}))
    assert status == 200 and "SERVICE_TOKEN" in json.dumps(body) and SECRET not in json.dumps(body)
    assert SECRET not in json.dumps(daemon.fleet.done) + json.dumps(daemon.fleet.results)


def test_a_secret_is_refused_before_it_crosses_the_channel(world):
    heard(world)
    status, body = put(world, "beta", {"version": "v", "set": {"agents.claude.env.SERVICE_TOKEN": SECRET}})
    assert status == 400 and SECRET not in json.dumps(body)
    assert store.pending(world.hub.state, "beta") == []


@pytest.mark.parametrize("change", [{"set": {"isolation.adapter": "none"}}, {"reset": ["isolation.adapter"]}, {"reset": ["isolation"]}])
def test_the_public_listener_keeps_its_read_only_keys_on_another_machine(world, change):
    heard(world)
    status, _ = put(world, "beta", {"version": "v", **change}, listener=api.PUBLIC)
    assert status == 403 and store.pending(world.hub.state, "beta") == []


@pytest.mark.parametrize("query, body", [({"repository": "owner/app"}, None), (None, {"version": "v", "repository": "owner/app"}),
                                         (None, {"set": {}}), (None, {"version": "v", "set": ["queue.parallel"]}), (None, [1])])
def test_what_cannot_be_sent_to_another_machine_is_400(world, query, body):
    heard(world)
    status, _ = get(world, "beta", query) if body is None else put(world, "beta", body)
    assert status == 400 and store.pending(world.hub.state, "beta") == []


@pytest.mark.parametrize("kind, args, status", [("settings.get", {"section": "nope"}, 404),
                                                ("settings.put", {"version": "v", "set": ["queue.parallel"]}, 400),
                                                ("settings.put", {"version": "v", "set": {"a..b": 1}}, 400)])
def test_the_runner_answers_a_bad_command_as_the_local_route(world, kind, args, status):
    daemon = world.runner.daemon()
    daemon.fleet.apply(daemon, {"commands": [{"id": "c1", "kind": kind, "args": args}]})
    result, = daemon.fleet.results
    assert result["outcome"] == "ok" and result["detail"]["status"] == status


def late(world, daemon, call):
    """What `GET /api/commands/{id}` says of the command `call()` left at 202, once the runner `daemon` has run it."""
    heard(world)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(channel, "await_result", lambda state, id, wait: None)
        status, sent = call()
    assert status == 202 and sent["state"] == "sent"
    serve(world, daemon).join()
    status, body = command_status(world, sent["command"])
    assert status == 200 and body["state"] == "done"
    return body["status"], body["body"]


@pytest.mark.parametrize("query, status", [({}, 200), ({"section": "queue"}, 200), ({"section": "providers"}, 200),
                                           ({"section": "roles"}, 200), ({"section": "nope"}, 404)])
def test_a_late_view_is_read_from_the_command(world, query, status):
    daemon = world.runner.daemon()
    assert late(world, daemon, lambda: get(world, "beta", query))[0] == status


@pytest.mark.parametrize("change, status", [({"set": {"queue.parallel": 4}}, 200),
                                            ({"set": {"daemon.poll_interval": 7}}, 400),
                                            ({"set": {"queue.parallel": "many"}}, 400),
                                            ({"version": "old", "set": {"queue.parallel": 4}}, 409)])
def test_a_late_write_is_read_from_the_command(world, change, status):
    daemon = world.runner.daemon()
    body = {"version": version_of(runner_file(world)), **change}
    assert late(world, daemon, lambda: put(world, "beta", body))[0] == status
