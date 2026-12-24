"""R2: stop, restart and repin of a task leased to another machine are relayed to it, and its answer is the owner's answer."""
import io
import json
import threading
import time
import urllib.error
import urllib.request
from types import SimpleNamespace

import pytest

from tests.engine import held_leases
from tests.engine.test_daemon import Machine, REPOSITORY as HUB_REPOSITORY
from tests.engine.test_fleet_runner import REPOSITORY as RUNNER_REPOSITORY, World, add_task
from vataga.engine import api, application, inbox, repin
from vataga.engine.fleet import channel, relay, replica, store
from vataga.engine.journal import Journal

HUB = '[machine]\nname = "alpha"\n[hub]\nport = 5\nrelay_wait = 90\n[queue]\nparallel = 1\n'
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
    hub = Machine(tmp_path / "hub", 'core = "pull"\n' + HUB)
    daemon = hub.daemon()
    server = SimpleNamespace(daemon=daemon, loaded=daemon.loaded, state=hub.state)
    store.save_machine(hub.state, store.Machine("beta", "digest", store.now_text(), None))
    held_leases.hold(hub.state, REF, "beta", (1, "alpha"))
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
    reference = add_task(world.runner, daemon)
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
    held_leases.hold(world.hub.state, f"{HUB_REPOSITORY}#3", "alpha", (1, "alpha"))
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
    assert (command.kind, command.args) == (kind, {"reference": REF, **({"keep_branch": False} if kind == "restart" else {})})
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
    world.monkeypatch.setattr(module, name, lambda engine, ref, **_: calls.append(ref.text()) or value)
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


# R3: answers to a question another machine holds.

ASK = {"asked": "owner yes on merge", "options": {}, "head": "h1", "source": "engine"}
REMOTE = f"{RUNNER_REPOSITORY}#1@0~beta"


def runner_question(world, ask=ASK):
    """The runner daemon with an open question on its task 1, and the hub's replica of that journal."""
    daemon, _ = runner_task(world)
    journal = Journal(RUNNER_REPOSITORY, "1", daemon.engine(RUNNER_REPOSITORY).state)
    journal.append(ask)
    copy = Journal(RUNNER_REPOSITORY, "1", replica.root_of(world.hub.state, "beta"))
    copy.path.parent.mkdir(parents=True, exist_ok=True)
    copy.path.write_bytes(journal.path.read_bytes())
    return daemon, journal, copy


def answered(journal):
    return [entry for entry in journal.read() if entry.get("source") == "owner"]


def answer_post(world, body):
    return api.ROUTES[("POST", "/api/answer")](world.server, {}, {}, json.dumps(body).encode())


def deliver(world, daemon):
    """A poll pair of the runner: the hub's pending commands run and their results are recorded."""
    commands = store.pending(world.hub.state, "beta")
    daemon.fleet.apply(daemon, {"commands": [vars(one) for one in commands]})
    channel.record(world.hub.state, world.server.loaded, store.machines(world.hub.state)["beta"], daemon.fleet.results)


def test_an_offline_answer_is_queued_and_recorded_once_after_a_hub_restart(world):
    daemon, journal, copy = runner_question(world)
    before = copy.path.read_bytes()
    status, first = answer_post(world, {"qid": REMOTE, "option": "yes"})
    assert status == 202 and first["queued"] is True
    status, second = answer_post(world, {"qid": REMOTE, "option": "yes"})       # a second delivery
    command, other = store.pending(world.hub.state, "beta")
    assert (command.id, other.id) == (first["command"], second["command"])
    assert (command.kind, command.args) == ("answer", {"qid": f"{RUNNER_REPOSITORY}#1@0", "option": "yes", "text": None})
    world.server.daemon = world.hub.daemon()                                     # the hub restarts
    channel.SEEN.clear()
    deliver(world, daemon)
    assert [entry["result"] for entry in answered(journal)] == ["yes"]
    assert command_status(world, first["command"]) == (200, {"state": "done", "status": 200, "body": {"ok": True}})
    assert command_status(world, second["command"]) == (200, {"state": "done", "status": 409, "body": {"error": "already answered"}})
    assert copy.path.read_bytes() == before                                      # the hub never appends to a replica
    assert not Journal(RUNNER_REPOSITORY, "1", world.hub.state).path.exists()


def online_post(world, daemon, body):
    heard(world)
    thread = serve(world, daemon)
    try:
        return answer_post(world, body)
    finally:
        thread.join()


def test_an_online_answer_is_the_runners_result(world):
    daemon, journal, _ = runner_question(world)
    assert online_post(world, daemon, {"qid": REMOTE, "option": "yes"}) == (200, {"ok": True})
    assert online_post(world, daemon, {"qid": REMOTE, "option": "yes"}) == (409, {"error": "already answered"})
    assert len(answered(journal)) == 1


def test_a_bad_option_of_a_remote_question_names_the_options(world):
    daemon, journal, _ = runner_question(world)
    status, body = online_post(world, daemon, {"qid": REMOTE, "option": "bogus"})
    assert status == 409 and "bogus" in body["error"] and "yes" in body["options"]
    assert answered(journal) == []


def test_a_local_qid_leased_to_a_machine_goes_to_it(world):
    status, body = answer_post(world, {"qid": f"{REF}@0", "option": "yes", "text": "go"})
    command, = store.pending(world.hub.state, "beta")
    assert (status, body) == (202, {"queued": True, "command": command.id})
    assert command.args == {"qid": f"{REF}@0", "option": "yes", "text": "go"}
    assert not Journal(HUB_REPOSITORY, "1", world.hub.state).path.exists()


def test_a_choice_is_sent_as_a_choice(world):
    assert answer_post(world, {"qid": REMOTE, "choice": {"text": "my words"}})[0] == 202
    command, = store.pending(world.hub.state, "beta")
    assert command.args == {"qid": f"{RUNNER_REPOSITORY}#1@0", "choice": None, "text": "my words"}


def test_an_answer_for_a_machine_the_hub_does_not_know_is_not_queued(world):
    qid = f"{RUNNER_REPOSITORY}#1@0~gamma"
    assert answer_post(world, {"qid": qid, "option": "yes"}) == (409, {"error": "gamma offline"})
    assert store.pending(world.hub.state, "gamma") == []


@pytest.mark.parametrize("key, args", [("a:one", {"choice": "one", "text": None}), ("c:0", {"custom": "c:0"}),
                                       ("e:yes", {"option": "yes", "text": None}), ("yes", {"option": "yes", "text": None})])
def test_a_bot_tap_on_a_remote_question_is_queued_the_same_way(world, key, args):
    assert world.server.daemon.answer_tap(REMOTE, key, 42) == "queued"
    command, = store.pending(world.hub.state, "beta")
    assert (command.kind, command.args) == ("answer", {"qid": f"{RUNNER_REPOSITORY}#1@0", **args})


def test_a_bot_tap_gets_the_runners_ok_and_refusal(world):
    daemon, journal, _ = runner_question(world)
    heard(world)
    for key, expected in (("e:bogus", "is not an option"), ("e:yes", "ok"), ("e:yes", "already answered")):
        thread = serve(world, daemon)
        assert expected in world.server.daemon.answer_tap(REMOTE, key, 42)
        thread.join()
    assert len(answered(journal)) == 1


@pytest.mark.parametrize("act", [lambda ctx: application.answer_option(ctx, REMOTE, "yes", None),
                                 lambda ctx: application.answer_choice(ctx, REMOTE, None, "text")])
def test_the_application_layer_relays_an_answer(world, act):
    found = act(world.server)
    command, = store.pending(world.hub.state, "beta")
    assert command.kind == "answer" and found == {"queued": True, "command": command.id}


def test_a_busy_task_keeps_the_answer_for_the_next_tick(world):
    daemon, journal, _ = runner_question(world)
    answer_post(world, {"qid": REMOTE, "option": "yes"})
    with inbox.step_lock(journal, 1):
        world.monkeypatch.setattr(daemon.engine(RUNNER_REPOSITORY).loaded, "value", _answer_wait(daemon.engine(RUNNER_REPOSITORY).loaded))
        deliver(world, daemon)
        assert daemon.fleet.results == [] and len(store.pending(world.hub.state, "beta")) == 1
    daemon.fleet.tick(daemon)
    assert len(answered(journal)) == 1 and daemon.fleet.results[-1]["detail"]["status"] == 200


def _answer_wait(loaded):
    original = loaded.value
    return lambda path, *rest: 0 if path == "inbox.answer_wait" else original(path, *rest)


@pytest.mark.parametrize("qid, status", [("other/repo#1@0", 404), ("nonsense", 400), (None, 400)])
def test_runner_refuses_an_answer_it_cannot_place(world, qid, status):
    daemon = world.runner.daemon()
    daemon.fleet.apply(daemon, {"commands": [{"id": "c1", "kind": "answer", "args": {"qid": qid, "option": "yes"}}]})
    result, = daemon.fleet.results
    assert result["outcome"] == "ok" and result["detail"]["status"] == status
