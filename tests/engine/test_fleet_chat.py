"""C2: chat with a session of another machine is relayed to it; its outbox, agent and journal are that machine's."""
import json
import threading
import time
from dataclasses import replace
from types import SimpleNamespace

import pytest

from tests.engine import held_leases
from tests.engine.test_api_schema import problems
from tests.engine.test_fleet_relay import heard, world  # noqa: F401  (`world`: a hub `alpha` and a runner `beta`)
from tests.engine.test_fleet_runner import REPOSITORY, add_task
from vataga.engine import api, chat, inbox, isolation, run
from vataga.engine.fleet import channel, relay, replica, store
from vataga.engine.journal import Journal

REF = f"{REPOSITORY}#1"


def role(session):
    return ({"started": "worker", "model": "claude:opus"}, {"step": "worker", "result": "done", "session": session})


@pytest.fixture
def moved(world):  # noqa: F811
    """Task 1 was worked on by `alpha` (the hub, session `s-alpha`), then moved to `beta` (session `s-beta`), whose journal
    the hub holds as a replica."""
    daemon = world.runner.daemon()
    add_task(world.runner, daemon)
    engine = daemon.engine(REPOSITORY)
    remote = Journal(REPOSITORY, "1", engine.state)
    for entry in role("s-beta"):
        remote.append(entry)
    local = Journal(REPOSITORY, "1", world.hub.state)
    for entry in role("s-alpha"):
        local.append(entry)
    copy = Journal(REPOSITORY, "1", replica.root_of(world.hub.state, "beta"))
    copy.path.parent.mkdir(parents=True, exist_ok=True)
    copy.path.write_bytes(remote.path.read_bytes())
    held_leases.hold(world.hub.state, REF, "beta", (1, "alpha"))
    hub = world.server.daemon
    hub_engine = replace(engine, state=world.hub.state)
    world.server.daemon = SimpleNamespace(state=world.hub.state, loaded=hub.loaded, fleet=hub.fleet, ask_chat=lambda ref: None,
                                          engines=lambda: {REPOSITORY: hub_engine}, facts=lambda: {})

    def agent(engine, model, session, folder, text, *rest, **kwargs):
        machine = "alpha" if engine.state == world.hub.state else "beta"
        return f"{machine} {session}: {text}", None
    world.monkeypatch.setattr(chat, "turn", agent)
    world.monkeypatch.setattr(isolation, "required", lambda *a: False)
    return SimpleNamespace(world=world, daemon=daemon, remote=remote, local=local, copy=copy, engine=engine, hub_engine=hub_engine)


def validated(route, status, body):
    assert problems(route, status, json.loads(json.dumps(body))) == []
    return status, body


def post(moved, **given):
    body = json.dumps({"ref": REF, **given}).encode()
    return validated("POST /api/chat", *api.ROUTES[("POST", "/api/chat")](moved.world.server, {}, {}, body))


def get(moved, id, **query):
    return validated("GET /api/chat", *api.ROUTES[("GET", "/api/chat")](moved.world.server, {"ref": REF, "id": id, **query}, {}, b""))


def deliver(moved, finish=True):
    """A poll pair of the runner: the pending commands run (the pool's work only with `finish`) and their results are recorded."""
    world, daemon = moved.world, moved.daemon
    commands = store.pending(world.hub.state, "beta")
    daemon.fleet.apply(daemon, {"commands": [vars(one) for one in commands]})
    if finish:
        waiting, world.runner.pool.waiting = world.runner.pool.waiting, []
        for future, function, given in waiting:             # as a thread pool does: an exception is the future's
            try:
                future.set_result(function(*given))
            except Exception as error:
                future.set_exception(error)
        for id, (kind, args) in list(daemon.fleet.waiting.items()):
            daemon.fleet.run_command(daemon, id, kind, args)
    channel.record(world.hub.state, world.server.loaded, store.machines(world.hub.state)["beta"], daemon.fleet.results)


def flushed(moved):
    """The daemon loop of the runner: the messages admitted are sent (a flush in its pool) under the slot check."""
    moved.daemon.flush_chats()
    moved.daemon.flush_waiting_chats()
    waiting, moved.world.runner.pool.waiting = moved.world.runner.pool.waiting, []
    for future, function, given in waiting:
        future.set_result(function(*given))


def talk(moved, **given):
    """A message to the machine `beta` and its answer once the runner's loop has sent it: `(status, message)` of the read."""
    status, body = online(moved, lambda: post(moved, text="hi", **given))
    if status != 202:
        return status, body
    assert body["state"] == "queued"                        # the runner only admits it; its loop sends it
    flushed(moved)
    return online(moved, lambda: get(moved, body["id"], machine="beta"))


def online(moved, call):
    """`call` on the hub while the runner is online and takes the command."""
    heard(moved.world)

    def serve():
        end = time.monotonic() + 10
        while time.monotonic() < end:
            if store.pending(moved.world.hub.state, "beta"):
                return deliver(moved)
            time.sleep(0.01)
    thread = threading.Thread(target=serve)
    thread.start()
    try:
        return call()
    finally:
        thread.join()


def no_wait(moved):
    loaded = moved.world.server.loaded
    original = loaded.value
    moved.world.monkeypatch.setattr(loaded, "value", lambda path: 0 if path == "hub.relay_wait" else original(path))


@pytest.mark.parametrize("given", [{}, {"machine": "beta"}])
def test_the_selected_or_named_machine_answers_through_its_own_session(moved, given):
    before = moved.copy.path.read_bytes()
    status, body = talk(moved, **given)
    assert (status, body["state"], body["reply"], body["session"]) == (200, "replied", "beta s-beta: hi", "s-beta")
    assert moved.copy.path.read_bytes() == before
    assert not chat.outbox(moved.hub_engine, inbox.refs.parse(moved.hub_engine.loaded, REF)).path.exists()
    assert online(moved, lambda: get(moved, body["id"])) == (200, body)


@pytest.mark.parametrize("machine", ["", "alpha"])
def test_the_old_session_answers_here(moved, machine):
    status, body = post(moved, text="hi", machine=machine)
    assert (status, body["state"]) == (202, "queued")        # the hub's own loop sends it
    chat.flush(moved.hub_engine, inbox.refs.parse(moved.hub_engine.loaded, REF))
    assert store.pending(moved.world.hub.state, "beta") == []
    status, body = get(moved, body["id"])
    assert (status, body["reply"]) == (200, "alpha s-alpha: hi")


def test_the_entry_goes_with_the_message(moved):
    for entry in role("s-beta-2"):
        moved.remote.append(entry)
    assert talk(moved, entry=1, machine="beta")[1]["session"] == "s-beta"
    status, body = talk(moved, entry=0, machine="beta")
    assert status == 409 and "entry 0" in body["error"]


@pytest.mark.parametrize("given", [{}, {"machine": "beta"}, {"machine": "gamma"}])
def test_offline_is_409_and_never_queued(moved, given):
    machine = given.get("machine", "beta")
    assert post(moved, text="hi", **given) == (409, {"error": f"{machine} offline"})
    assert store.pending(moved.world.hub.state, machine) == []


def test_a_message_read_from_an_offline_machine_is_409(moved):
    assert get(moved, "nope") == (409, {"error": "beta offline"})
    assert get(moved, "nope", machine="") == (404, {"error": "no such message"})


def test_an_unknown_message_of_the_machine_is_404(moved):
    assert online(moved, lambda: get(moved, "nope", machine="beta")) == (404, {"error": "no such message"})


def test_a_busy_role_queues_the_message_there(moved):
    moved.remote.append({"started": "worker", "handle": "h1", "runs": "agent", "source": "engine"})
    status, body = online(moved, lambda: post(moved, text="hi"))
    assert (status, body["state"]) == (202, "queued")


def test_a_slow_reply_does_not_hold_the_runner_and_is_read_as_the_command(moved):
    heard(moved.world)
    no_wait(moved)
    status, sent = post(moved, text="hi")
    assert status == 202 and sent == {"command": sent["command"], "state": "sent"}
    deliver(moved, finish=False)
    deliver(moved, finish=False)                            # delivered again while it runs: one send only
    assert moved.daemon.fleet.results == [] and len(moved.world.runner.pool.waiting) == 1
    moved.daemon.kick.clear()
    deliver(moved)
    assert moved.daemon.kick.is_set()
    status, found = validated("GET /api/commands/{id}",
                              *api.ROUTES[("GET", "/api/commands/{id}")](moved.world.server, {}, {":name": sent["command"]}, b""))
    assert (found["status"], found["body"]["state"]) == (202, "queued")
    flushed(moved)
    assert chat.get(moved.engine, inbox.refs.parse(moved.engine.loaded, REF), found["body"]["id"])["reply"] == "beta s-beta: hi"


@pytest.mark.parametrize("machine", [1, ["beta"]])
def test_a_machine_that_is_no_name_is_400(moved, machine):
    assert post(moved, text="hi", machine=machine)[0] == 400


@pytest.mark.parametrize("args, status", [({"reference": "other/repo#1", "text": "hi"}, 404), ({"reference": REF}, 400),
                                          ({"reference": REF, "text": " "}, 400), ({"reference": REF, "text": "hi", "entry": "1"}, 400)])
def test_the_runner_checks_the_command(moved, args, status):
    moved.daemon.fleet.apply(moved.daemon, {"commands": [{"id": "c1", "kind": "chat", "args": args}]})
    result, = moved.daemon.fleet.results
    assert result["outcome"] == "ok" and result["detail"]["status"] == status


def test_the_detail_lists_every_machine_s_sessions(moved):
    moved.world.monkeypatch.setattr(run, "read", lambda *a, **k: SimpleNamespace(title="t", closed=True))
    moved.world.monkeypatch.setattr(api, "listed_rows", lambda server: [])
    moved.world.monkeypatch.setattr(inbox, "task_actions", lambda *a: (False, []))
    status, body = validated("GET /api/task", *api.ROUTES[("GET", "/api/task")](moved.world.server, {"ref": REF}, {}, b""))
    assert [(one["machine"], one["entry"], one["session"], one["open"]) for one in body["sessions"]] == [
        ("", 1, "s-alpha", "claude --resume s-alpha"), ("beta", 1, "s-beta", "claude --resume s-beta")]


@pytest.mark.parametrize("crashed", [False, True])
def test_a_command_delivered_again_after_a_restart_admits_no_second_message(moved, crashed):
    """The hub redelivers a command without a result to a restarted runner: the message of the first delivery is the one."""
    calls = []
    agent = chat.turn
    moved.world.monkeypatch.setattr(chat, "turn", lambda *a, **k: calls.append(a) or agent(*a, **k))
    heard(moved.world)
    no_wait(moved)
    sent = post(moved, text="hi")[1]
    deliver(moved, finish=False)
    (future, function, given), = moved.world.runner.pool.waiting
    moved.world.runner.pool.waiting = []
    box = chat.outbox(moved.engine, inbox.refs.parse(moved.engine.loaded, REF))
    function(*given)                                        # the first runner admits it and goes before recording the result
    if crashed:                                             # its loop sent it too
        flushed(moved)
    moved.daemon = moved.world.runner.daemon()              # a fresh Runner: nothing waits in memory
    deliver(moved)
    flushed(moved)                                          # its loop reads the outbox at start
    message, = chat.fold(box.read()).values()
    assert (message["state"], len(calls)) == ("replied", 1)
    result, = moved.daemon.fleet.results
    assert result["id"] == sent["command"] and result["detail"]["body"]["id"] == message["id"]


def test_fleet_chat_waits_for_slot(moved):
    """Every slot of the runner is busy: the relayed message stays queued, and goes when one frees."""
    heard(moved.world)
    moved.daemon.busy["held#1"] = object()                  # `queue.parallel` is 1: the only slot is taken
    moved.daemon.known["held#1"] = SimpleNamespace(repository=REPOSITORY)
    moved.daemon.takes_slot = lambda reference: True
    status, body = online(moved, lambda: post(moved, text="hi", machine="beta"))
    assert (status, body["state"]) == (202, "queued")
    flushed(moved)
    assert online(moved, lambda: get(moved, body["id"], machine="beta"))[1]["state"] == "queued"
    del moved.daemon.busy["held#1"]
    flushed(moved)
    assert online(moved, lambda: get(moved, body["id"], machine="beta"))[1]["state"] == "replied"


def test_a_redelivered_message_is_answered_while_a_step_holds_the_task(moved):
    heard(moved.world)
    no_wait(moved)
    post(moved, text="hi")
    deliver(moved, finish=False)
    (future, function, given), = moved.world.runner.pool.waiting
    moved.world.runner.pool.waiting = []
    function(*given)
    moved.daemon = moved.world.runner.daemon()

    def held(*a):
        raise AssertionError("an admitted message needs no step lock")
    moved.world.monkeypatch.setattr(inbox, "step_lock", held)
    deliver(moved)
    assert moved.daemon.fleet.results[0]["detail"]["body"]["state"] == "queued"
