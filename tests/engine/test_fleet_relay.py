"""R2: stop, restart and repin of a task leased to another machine are relayed to it, and its answer is the owner's answer."""
import io
import json
import threading
import time
import urllib.error
import urllib.request
from types import SimpleNamespace

import pytest

from tests.engine.test_daemon import Machine, REPOSITORY as HUB_REPOSITORY
from tests.engine.test_fleet_runner import REPOSITORY as RUNNER_REPOSITORY, World, lease
from vataga.engine import api, application, inbox, repin
from vataga.engine.fleet import channel, relay, store
from vataga.engine.journal import Journal

HUB = '[machine]\nname = "alpha"\n[hub]\nport = 5\n[queue]\nparallel = 1\n'
REF = f"{HUB_REPOSITORY}#1"
RUNNING = {"started": "worker", "handle": "h1", "runs": "agent", "source": "engine"}
ROUTES = [("/api/task/stop", "ref", "stop"), ("/api/task/restart", "ref", "restart"), ("/api/repin", "reference", "repin")]


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A hub `alpha` with task 1 leased to the runner `beta`."""
    monkeypatch.delenv("VATAGA_CONFIG", raising=False)
    monkeypatch.setattr(channel, "SEEN", {})
    for name in ("hub", "runner"):
        (tmp_path / name).mkdir()
    hub = Machine(tmp_path / "hub", HUB)
    daemon = hub.daemon()
    server = SimpleNamespace(daemon=daemon, loaded=daemon.loaded, state=hub.state)
    store.save_machine(hub.state, store.Machine("beta", "digest", store.now_text(), None))
    store.grant(hub.state, REF, "beta", (1, "alpha"))
    runner = World(tmp_path / "runner", SimpleNamespace(url="http://127.0.0.1:9"))
    found = SimpleNamespace(hub=hub, server=server, runner=runner, tmp=tmp_path, monkeypatch=monkeypatch)
    yield found
    runner.stop()


def heard(world):
    """A poll of `beta` arrives: it is online."""
    assert channel.heartbeat(world.hub.state, "beta", "digest", {}, api.datetime.now().astimezone())


def post(world, path, key, reference=REF, headers=None):
    return api.ROUTES[("POST", path)](world.server, {}, headers or {}, json.dumps({key: reference}).encode())


def command_status(world, id):
    return api.ROUTES[("GET", "/api/commands/{id}")](world.server, {}, {":name": id}, b"")


def runner_task(world):
    """The runner daemon holding the task the hub leased to it."""
    daemon = world.runner.daemon()
    reference = lease(world.runner, daemon)
    assert reference.rpartition("#")[2] == "1"
    return daemon, reference


def serve(world, daemon, count=1):
    """The runner's side in a thread: it takes the hub's commands, runs them and reports, as a poll pair does."""
    def work():
        end = time.monotonic() + 10
        while time.monotonic() < end:
            commands = store.pending(world.hub.state, "beta")
            if commands:
                daemon.fleet.apply(daemon, {"commands": [vars(one) for one in commands]})
                row = store.machines(world.hub.state)["beta"]
                channel.record(world.hub.state, world.server.loaded, row, daemon.fleet.results)
                return
            time.sleep(0.01)
    thread = threading.Thread(target=work)
    thread.start()
    return thread


def relayed(world, daemon, path, key):
    """The route's answer for a task of the runner `daemon`, which holds the reference the hub leased."""
    reference = f"{RUNNER_REPOSITORY}#1"
    world.monkeypatch.setattr(relay, "owner_of", lambda found, asked: "beta")
    world.monkeypatch.setattr(api, "locate", lambda server, text: (None, SimpleNamespace(text=lambda: text)))
    heard(world)
    thread = serve(world, daemon)
    try:
        return post(world, path, key, reference)
    finally:
        thread.join()


def test_owner_of_is_the_machine_of_the_lease_or_empty(world):
    daemon = world.server.daemon
    assert relay.owner_of(daemon, REF) == "beta"
    assert relay.owner_of(daemon, f"{HUB_REPOSITORY}#2") == ""
    store.grant(world.hub.state, f"{HUB_REPOSITORY}#3", "alpha", (1, "alpha"))
    assert relay.owner_of(daemon, f"{HUB_REPOSITORY}#3") == ""


@pytest.mark.parametrize("path, key, kind", ROUTES)
def test_offline_is_409_and_nothing_is_enqueued(world, path, key, kind):
    assert post(world, path, key) == (409, {"error": "beta offline"})
    assert store.pending(world.hub.state, "beta") == []


@pytest.mark.parametrize("path, key, kind", ROUTES)
def test_no_answer_in_time_is_202_and_done_is_read_later(world, path, key, kind):
    heard(world)
    world.monkeypatch.setattr(world.server.loaded, "value", _value(world.server.loaded, 0))
    status, body = post(world, path, key)
    command, = store.pending(world.hub.state, "beta")
    assert (status, body) == (202, {"command": command.id, "state": "sent"})
    assert (command.kind, command.args) == (kind, {"reference": REF})
    assert command_status(world, command.id) == (200, {"state": "sent"})
    row = store.machines(world.hub.state)["beta"]
    channel.record(world.hub.state, world.server.loaded, row,
                   [{"id": command.id, "outcome": "ok", "detail": {"status": 409, "body": {"error": "already stopping"}}}])
    assert command_status(world, command.id) == (200, {"state": "done", "status": 409, "body": {"error": "already stopping"}})


def _value(loaded, wait):
    original = loaded.value
    return lambda path: wait if path == "hub.relay_wait" else original(path)


def test_an_unknown_command_is_404(world):
    assert command_status(world, "nope")[0] == 404


@pytest.mark.parametrize("outcome, detail", [("unknown command", {}), ("refused", {"reason": "OSError: disk"})])
def test_a_command_the_machine_could_not_run_is_409(world, outcome, detail):
    heard(world)

    def answer():
        while not (commands := store.pending(world.hub.state, "beta")):
            time.sleep(0.01)
        row = store.machines(world.hub.state)["beta"]
        channel.record(world.hub.state, world.server.loaded, row, [{"id": commands[0].id, "outcome": outcome, "detail": detail}])
    thread = threading.Thread(target=answer, daemon=True)
    thread.start()
    status, body = post(world, "/api/task/stop", "ref")
    thread.join()
    assert status == 409 and "beta" in body["error"] and (detail.get("reason", "update") in body["error"])


def test_a_forged_machine_header_has_no_effect(world):
    heard(world)
    store.save_machine(world.hub.state, store.Machine("gamma", "other", store.now_text(), None))
    world.monkeypatch.setattr(world.server.loaded, "value", _value(world.server.loaded, 0))
    assert post(world, "/api/task/stop", "ref", headers={":machine": "gamma"})[0] == 202
    assert store.pending(world.hub.state, "gamma") == [] and len(store.pending(world.hub.state, "beta")) == 1
    local = f"{HUB_REPOSITORY}#2"                       # not leased: it is this machine's, whatever a header says
    assert post(world, "/api/task/stop", "ref", local, {":machine": "beta"}) == (409, {"error": "the task has no running round"})
    assert len(store.pending(world.hub.state, "beta")) == 1


def test_online_runner_stops_and_answers_for_itself(world):
    daemon, _ = runner_task(world)
    journal = Journal(RUNNER_REPOSITORY, "1", daemon.engine(RUNNER_REPOSITORY).state)
    journal.append(RUNNING)
    assert relayed(world, daemon, "/api/task/stop", "ref") == (200, {"ok": True})
    assert journal.read()[-1]["stopping"] == [{"step": "worker", "handle": "h1"}]
    assert daemon.kick.is_set()


@pytest.mark.parametrize("path, key, status, reason", [("/api/task/stop", "ref", 409, "no running round"),
                                                       ("/api/task/restart", "ref", 409, "not stopped"),
                                                       ("/api/repin", "reference", 422, "")])
def test_online_runner_refuses_with_the_local_status(world, path, key, status, reason):
    daemon, _ = runner_task(world)
    got, body = relayed(world, daemon, path, key)
    assert got == status and reason in body["error"]


@pytest.mark.parametrize("path, key, module, name, value, expected", [
    ("/api/task/restart", "ref", inbox, "restart_task", None, {"ok": True}),
    ("/api/repin", "reference", repin, "repin", {"hash": "h", "differs": True}, {"hash": "h", "differs": True})])
def test_online_runner_answers_as_the_local_route(world, path, key, module, name, value, expected):
    daemon, reference = runner_task(world)
    calls = []
    world.monkeypatch.setattr(module, name, lambda engine, ref: calls.append(ref.text()) or value)
    assert relayed(world, daemon, path, key) == (200, expected)
    assert calls == [reference]


@pytest.mark.parametrize("reference", ["other/repo#1", None])
def test_runner_answers_404_for_a_repository_it_does_not_serve(world, reference):
    daemon = world.runner.daemon()
    daemon.fleet.apply(daemon, {"commands": [{"id": "c1", "kind": "stop", "args": {"reference": reference}}]})
    result, = daemon.fleet.results
    assert result["outcome"] == "ok" and result["detail"]["status"] == 404


def test_a_recorded_result_wakes_the_waiting_request(world):
    heard(world)

    def answer():
        while not (commands := store.pending(world.hub.state, "beta")):
            time.sleep(0.01)
        time.sleep(0.2)                                  # the request is in its wait by now
        row = store.machines(world.hub.state)["beta"]
        channel.record(world.hub.state, world.server.loaded, row,
                       [{"id": commands[0].id, "outcome": "ok", "detail": {"status": 200, "body": {"ok": True}}}])
    world.monkeypatch.setattr(world.server.loaded, "value", _value(world.server.loaded, 8))
    thread = threading.Thread(target=answer, daemon=True)
    thread.start()
    begun = time.monotonic()
    assert post(world, "/api/task/stop", "ref") == (200, {"ok": True})
    assert time.monotonic() - begun < 4                  # not the end of relay_wait
    thread.join()


def test_a_command_that_is_no_owner_action_reads_as_done(world):
    command = store.enqueue(world.hub.state, "beta", "release", {"reference": REF})
    row = store.machines(world.hub.state)["beta"]
    channel.record(world.hub.state, world.server.loaded, row, [{"id": command.id, "outcome": "ok", "detail": {}}])
    assert command_status(world, command.id) == (200, {"state": "done", "status": 200, "body": {"ok": True}})


@pytest.mark.parametrize("act, kind", [(application.stop_task, "stop"), (application.restart_task, "restart")])
def test_the_application_layer_relays_as_the_route(world, act, kind):
    with pytest.raises(inbox.AnswerError, match="beta offline"):
        act(world.server, REF)
    heard(world)
    world.monkeypatch.setattr(world.server.loaded, "value", _value(world.server.loaded, 0))
    found = act(world.server, REF)
    command, = store.pending(world.hub.state, "beta")
    assert command.kind == kind and found == {"command": command.id, "state": "sent"}


def asked(monkeypatch, port, code):
    """`ask_local` of a POST against a listener answering `code`, on a machine with that `hub.port`: the wait it gave."""
    values = {"api.port": 1, "hub.port": port, "hub.relay_wait": 20}
    waits = []

    def urlopen(request, timeout):
        waits.append(timeout)
        if code == 200:
            return io.BytesIO(b"{}")
        raise urllib.error.HTTPError(request.full_url, code, "", {}, io.BytesIO(b'{"error": "why"}'))
    monkeypatch.setattr(api, "token", lambda loaded: "t")
    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    try:
        api.ask_local(SimpleNamespace(value=values.__getitem__), "/api/task/stop", {"ref": REF})
    finally:
        found = waits[0]
    return found


def test_only_a_hub_waits_longer_for_a_post(monkeypatch):
    assert asked(monkeypatch, 0, 200) == 30
    assert asked(monkeypatch, 5, 200) == 50


@pytest.mark.parametrize("code", [400, 404, 409])
def test_a_hub_reports_a_relayed_refusal_as_a_refusal(monkeypatch, code):
    with pytest.raises(api.LocalRefused, match="why"):
        asked(monkeypatch, 5, code)


@pytest.mark.parametrize("code", [400, 404])
def test_a_single_machine_still_falls_back_on_those(monkeypatch, code):
    with pytest.raises(OSError) as found:
        asked(monkeypatch, 0, code)
    assert not isinstance(found.value, api.LocalRefused)
