"""Steps of the `@task-1298` scenarios of `product/dispatch/core.feature`: the core serves alone.

The same world as `core_steps.py`: a real `Core` with its front door over fake repositories, the API on real ports of this machine (any free
one), and the own bot over a fake Telegram.
"""
import json
import queue
import socket
import threading
import urllib.request

import pytest
from pytest_bdd import given, then, when

from vataga.dispatch.adapters.door import Door
from vataga import cli
from vataga.engine import api, daemon, inbox, notify, runtimes, stands
from vataga.engine.adapters.command_check import CommandCheck
from vataga.engine.adapters import telegram_bot
from tests.product.patience import WAIT
from tests.product.steps.front_door_steps import QUESTION, turn_until as turns_until
from tests.product.steps.lost_steps import entries
from tests.product.steps.update_steps import worker_runs, worker_starts
from tests.product.update_world import UpdateWorld

OWNER = 7


def turn_until(world, predicate, what):
    turns_until(world, predicate, what, timeout=WAIT)       # a loaded machine is slow, not wrong


def free_ports(count):
    held = [socket.socket() for _ in range(count)]
    for one in held:
        one.bind(("127.0.0.1", 0))
    ports = [one.getsockname()[1] for one in held]
    for one in held:
        one.close()
    return ports


class Telegram:
    """The Bot API as the own bot calls it: what it was sent, and the updates the test hands to its long poll."""

    def __init__(self):
        self.calls, self.updates, self.sent = [], queue.Queue(), 0

    def __call__(self, url, payload, timeout):
        method = url.rsplit("/", 1)[1]
        self.calls.append((method, payload))
        if method == "getUpdates":
            try:
                return {"ok": True, "result": [self.updates.get(timeout=0.01)]}
            except queue.Empty:
                return {"ok": True, "result": []}
        if method == "sendMessage":
            self.sent += 1
            return {"ok": True, "result": {"message_id": self.sent, "chat": {"id": payload["chat_id"]}}}
        return {"ok": True, "result": True}

    def buttons(self, reference):
        """The `callback_data` of every button the bot has sent with a question of `reference`."""
        return [button["callback_data"] for method, payload in self.calls if method == "sendMessage" and reference in payload["text"]
                for row in (payload.get("reply_markup") or {}).get("inline_keyboard", []) for button in row if "callback_data" in button]

    def tap(self, data):
        self.updates.put({"update_id": 1, "callback_query": {"id": "tap-1", "data": data, "from": {"id": OWNER},
                                                              "message": {"message_id": 1, "chat": {"id": OWNER}}}})


@given("the machine serves the repositories alpha and beta")
def _serves_alpha_and_beta(scene, monkeypatch):
    pulled_machine(scene, monkeypatch, repositories=("alpha", "beta"))


def _every_repository_pulled(scene, monkeypatch):
    pulled_machine(scene, monkeypatch)


def pulled_machine(scene, monkeypatch, engine_extra="", repositories=("alpha",)):
    """A machine whose repositories are pulled, no core started yet."""
    scene.tmp.mkdir(parents=True, exist_ok=True)
    token = scene.tmp / "bot.token"
    token.write_text("123:secret\n")
    telegram = Telegram()
    monkeypatch.setitem(notify.NOTIFIERS, "bot", lambda loaded, log=print, **wiring: telegram_bot.build(loaded, log, http=telegram, **wiring))
    port, public_port = free_ports(2)
    settings = (f'[api]\nport = {port}\npublic_port = {public_port}\ntoken_file = "{scene.tmp / "api.token"}"\n'
                f'[web]\napi_url = "https://vataga.example"\n'
                f'[telegram]\nvia = "bot"\ntoken_file = "{token}"\nowners = [{OWNER}]\n')
    scene.update = UpdateWorld(scene.tmp, repositories=repositories, pulled=repositories, engine_extra=settings + engine_extra, core=False)
    scene.telegram = telegram
    scene.update.agent.verdicts[("worker", 1)] = QUESTION


@when("the machine's engine is installed and started")
def _installed_and_started(scene):
    world = scene.update
    daemon.install(world.tmp / "machine.toml", world.tmp / "units", state=world.state)
    world.start_core(door=Door)
    # the fake lists a start before it marks the run as running: wait for both, or `finish` is overwritten
    turn_until(world, lambda: worker_runs(world, "alpha", 1) and world.worker("alpha", 1) in world.agent.state, "the worker of task 1 to run")


@when("the machine's engine is installed")
def _installed(scene):
    world = scene.update
    scene.installed = daemon.install(world.tmp / "machine.toml", world.tmp / "units", state=world.state)


@then("only the unit of the core is written")
def _only_the_core(scene):
    units = scene.update.tmp / "units"
    assert [file.name for file in units.iterdir()] == [daemon.CORE_UNIT] and scene.installed == units / daemon.CORE_UNIT
    assert "engine core" in scene.installed.read_text()


@then("the command that ran the daemon's loop is gone")
def _no_daemon_command(scene):
    with pytest.raises(SystemExit) as refused:
        cli.main(["--config", str(scene.update.tmp / "machine.toml"), "engine", "daemon"])
    assert refused.value.code == 2


def get(world, path):
    server = world.core.door.server
    request = urllib.request.Request(f"http://127.0.0.1:{server.local_port}{path}", headers={"Authorization": f"Bearer {server.token}"})
    with urllib.request.urlopen(request, timeout=10) as answer:
        return json.loads(answer.read())


@then("the core answers the API, the bot and the chats")
def _core_answers(scene):      # a few seconds: the whole core, its servers and the bot's thread, which are the seam checked
    world, telegram = scene.update, scene.telegram
    # the API, over its port
    assert get(world, "/health")["ok"]
    assert set(get(world, "/api/queue")["order"]) >= {"alpha#1"}
    # the bot asks the owner the worker's question
    world.agent.finish(world.worker("alpha", 1))
    turn_until(world, lambda: telegram.buttons("alpha#1"), "the bot to send the question")
    # the chat of the task, written through the API while the task waits for the owner and no role runs
    status, found = api.post_chat(world.core.door.server, {}, {}, json.dumps({"ref": "alpha#1", "text": "hello"}).encode())
    assert status == 202, found
    turn_until(world, lambda: world.chat_turn() is not None, "the chat turn to start")
    world.finish_chat()
    turn_until(world, lambda: any(m["state"] == "replied" for m in world.outbox("alpha", 1).values()), "the reply to be recorded")
    # the bot takes the owner's tap
    world.agent.verdicts[("worker", 1)] = ("done", {})
    telegram.tap(telegram.buttons("alpha#1")[0])
    turn_until(world, lambda: inbox.open_ask(entries(world)) is None and "answerCallbackQuery" in [m for m, _ in telegram.calls],
               "the tap to answer the question")


# Scenario: The core updates its own code when it serves alone


@given("the core serves alone and a step of task 1 is in flight")
def _alone_with_a_step_in_flight(scene, monkeypatch):
    _every_repository_pulled(scene, monkeypatch)
    world = scene.update
    world.agent.verdicts[("worker", 1)] = ("done", {})
    held, waiting, start = threading.Event(), threading.Event(), world.agent.start

    def held_start(spec, *args, **kwargs):
        # blocked at the launch of the worker, when the step has all it reads: a read after the release could find a fact gone stale
        if spec.role == "worker" and not held.is_set():
            world.block_worker[("alpha", "1")] = held       # `release` and the end of the world let it go
            waiting.set()
            held.wait()
        return start(spec, *args, **kwargs)

    monkeypatch.setattr(world.agent, "start", held_start)
    world.start_core(door=Door)
    core_turns_until(world, waiting.is_set, "the worker step to be in flight", seconds=2)


def core_turns_until(world, predicate, what, seconds=0):
    """Turns of the core alone (the daemon of the world has no repository left, and a tick of it would update the code for the core), the clock
    `seconds` further at each. It stands by default: what the step in flight read stays fresh, so the step goes on to start its worker."""
    def turned():
        world.advance(seconds)
        world.core.tick()
        return predicate()
    world.wait_until(turned, what=what)


@when("the code of the engine moves")
def _code_moves(scene):
    world = scene.update
    scene.moved_to = world.remote.push("release")
    world.core.door.next_look = 0       # the door's next look at the ref is due
    core_turns_until(world, lambda: world.core.door.front.moved_to == scene.moved_to, "the core to see the new commit")


@then("the core updates the checkout after the step ends and exits to start again")
def _updates_after_the_step(scene):
    world = scene.update
    world.core.tick()
    assert world.core.exit_code is None and world.remote.head() == world.remote.first      # the step is still in flight
    world.release("alpha", 1)
    core_turns_until(world, lambda: world.core.exit_code is not None, "the core to ask to exit")
    assert world.core.exit_code == daemon.RESTART_CODE and world.remote.head() == scene.moved_to
    assert not world.core.flights and worker_starts(world, 1) == 1


@then("it takes its leases back at once on the new code")
def _takes_its_leases_back(scene):
    world = scene.update
    old = world.core
    held = old.store.lease("alpha#1")
    assert held is not None and held.executor == old.executor      # the worker it started goes on
    old.shutdown()
    new = world.start_core(door=Door)       # no turn and no time: the start itself takes the lease
    assert new.started_at == scene.moved_to
    assert new.store.lease("alpha#1").executor == new.executor != old.executor


# Scenario: The core tends the machine when it serves alone

LOCAL = ('[providers.box]\nkind = "local"\nruntime = "system"\nmodels = ["m"]\nmodel_path = "x.gguf"\nwindow = 5\n')


@given("the core serves alone")
def _the_core_serves_alone(scene, monkeypatch):
    pulled_machine(scene, monkeypatch, LOCAL)
    world = scene.update
    scene.unloaded, scene.scrubbed = [], []

    def unload(runtime, loaded, provider, state):
        scene.unloaded.append(provider)
        runtimes.update(state, provider, lambda found: {**found, "state": "stopped", "url": None, "unit": None, "engine": None})
    monkeypatch.setattr(type(runtimes.RUNTIMES["system"]), "unload", unload)
    # a model nobody has used for long, and a run's folder that a killed engine left unscrubbed
    old = "2020-01-01T00:00:00+00:00"
    runtimes.update(world.state, "box", lambda found: {**found, "state": "ready", "url": "http://127.0.0.1:9", "unit": "u",
                                                       "ready_at": old, "last_use": old})
    world.agent.pending_scrubs = lambda: ["left"]
    world.agent.scrub = lambda handle, hidden: scene.scrubbed.append(handle) or True
    world.engines["alpha"].command = CommandCheck(state=world.tmp / "checks")


@given("a stand is up that no round holds")
def _a_stand_nobody_holds(scene):
    world = scene.update
    scene.down = world.tmp / "down"
    context = {"folder": str(world.tmp), "checkout": str(world.tmp), "down": f"touch {scene.down}", "head": None, "branch": None, "ref": "alpha#9"}
    stands.take(world.tmp, {"app": 1}, ("alpha", "alpha#9", 1), {"app": context}, world.clock())


@when("the core's timed jobs run")
def _timed_jobs_run(scene):      # a second or so: the stand's `down` is a real process, which is the seam with the claims
    world = scene.update
    world.start_core(door=Door)
    core_turns_until(world, lambda: not stands.read(world.tmp) and scene.unloaded and scene.scrubbed, "the machine to be tended", seconds=2)


@then("the stand is taken down")
def _stand_taken_down(scene):
    assert scene.down.exists() and stands.read(scene.update.tmp) == []


@then("the local models and the leftovers of runs are tended as the daemon did")
def _models_and_leftovers(scene):
    assert scene.unloaded == ["box"] and runtimes.read(scene.update.state, "box")["state"] == "stopped"
    assert scene.scrubbed == ["left"]
