"""Steps of the `@task-1292` scenarios of `product/dispatch/core.feature`: the daemon as the front door of a pulled repository, and the duties
of the loop that the core does.

The same world as `core_steps.py` (`tests/product/update_world.py`): the real `Daemon` and a real `Core` over fake repositories, a turn at a
time, the clock the test's. What the owner does goes through the same functions the API's routes call (`vataga.engine.application`, `api`).
"""
import json
import time
from datetime import datetime

from pytest_bdd import given, parsers, then, when

from vataga.engine import api, application, daemon, inbox
from vataga.engine.decisions import Step
from vataga.engine.run import Outcome
from vataga.engine.writes import ledger, scopes
from vataga.dispatch.adapters import jobs
from tests.product.steps.core_steps import drive_core, idle
from tests.product.steps.gone_steps import alive
from tests.product.steps.lost_steps import context, entries, stop_in_world
from tests.product.steps.update_steps import drive, recorded, worker_runs
from tests.product.update_world import UpdateWorld

QUESTION = ("ask_owner", {"question": "which way?", "options": [{"id": "by-hand", "label": "By hand", "recommended": True},
                                                                 {"id": "other-way", "label": "Another way"}]})


def pulled_world(scene, **kw):
    scene.update = UpdateWorld(scene.tmp, repositories=kw.pop("repositories", ("alpha",)), pulled=kw.pop("pulled", ("alpha",)), **kw)
    return scene.update


def more(engine, ref):
    """A step that ends with a next step to take: the task is ready again at once."""
    return Outcome(Step("next"), "ok", "", more=True)


def turn_until(world, predicate, what, timeout=10):
    """Turns of the core (and of the daemon while it runs), the clock 2 seconds further at each, until the predicate holds; a step the test blocks
    is not waited for."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        world.advance(2)
        (world.tick if world.running.exit_code is None else world.core.tick)()
        if predicate():
            return
        time.sleep(0.005)
    raise AssertionError(f"timed out waiting for {what}")


def events_of(world, kind, reference="alpha#1"):
    return world.core.store.events(reference, kind)


def worked(world):
    """Task 1 has had its worker run and record its result: its session exists, so the owner may write to its chat."""
    drive(world, lambda: worker_runs(world, "alpha", 1), "the worker of task 1 to run")
    world.agent.finish(world.worker("alpha", 1))
    drive_core(world, lambda: recorded(world, "alpha", 1), "the result of the worker")


# ---- the owner's answer

@given("task 1 of the repository alpha asks the owner")
def _asks_the_owner(scene):
    world = pulled_world(scene)
    world.agent.verdicts[("worker", 1)] = QUESTION
    drive(world, lambda: worker_runs(world, "alpha", 1), "the worker of task 1 to run")
    world.agent.finish(world.worker("alpha", 1))
    drive_core(world, lambda: inbox.open_ask(entries(world)) is not None, "the question of task 1")


@when("the owner answers it in the inbox")
def _owner_answers(scene):
    world = scene.update
    world.agent.verdicts[("worker", 1)] = ("done", {})      # the worker that goes on with the answer is done
    scene.steps_before = len(world.core_steps("alpha"))
    asked = application.list_inbox(context(world))
    application.answer_choice(context(world), asked[0]["qid"], "by-hand", None)


@then(parsers.re(r'the core\'s store holds an? "(?P<kind>[a-z ]+)" event of task 1'))
def _store_holds_event(scene, kind):
    assert events_of(scene.update, kind), scene.update.core.store.events()


@then("no wake file of task 1 is left")
def _no_wake_file(scene):
    assert daemon.wakes(scene.update.state) == []


@then("the core steps task 1 with the answer")
def _core_steps_with_the_answer(scene):
    world = scene.update
    drive_core(world, lambda: len(world.core_steps("alpha")) > scene.steps_before and inbox.open_ask(entries(world)) is None, "the core to step task 1")
    found = entries(world)
    answer = next(i for i, e in enumerate(found) if (e.get("data") or {}).get("option") == "by-hand")
    assert any(e.get("started") == "worker" for e in found[answer + 1:]), found[answer:]      # the worker goes on, with the answer


# ---- the owner's stop

@when("the owner stops task 1")
def _owner_stops(scene):
    stop_in_world(scene)


@then("the core stops the worker of task 1")
def _core_stops_the_worker(scene):
    world = scene.update
    drive_core(world, lambda: not alive(scene, scene.handle) and any(e.get("ended") for e in entries(world)), "the worker to be stopped")
    assert not alive(scene, scene.handle)


# ---- a message to a task's chat

@given("task 1 of the repository alpha is in work")
def _in_work(scene):
    worked(pulled_world(scene))


@when("the owner writes to the chat of task 1")
def _owner_writes(scene):
    world = scene.update
    status, found = api.post_chat(context(world), {}, {}, json.dumps({"ref": "alpha#1", "text": "hello"}).encode())
    assert status == 202, found


@then("the core sends the message to the chat's agent once")
def _sent_once(scene):
    world = scene.update
    drive_core(world, lambda: world.chat_turn() is not None, "the chat turn to start")
    world.finish_chat()
    drive_core(world, lambda: any(m["state"] == "replied" for m in world.outbox("alpha", 1).values()), "the reply to be recorded")
    for _ in range(3):
        world.advance(2)
        world.tick()
    assert len(world.agent.chat_turns) == 1, world.agent.chat_turns


# ---- the queue

@given("task 1 of the repository alpha is ready and no slot is free")
def _ready_no_slot(scene):
    world = pulled_world(scene, repositories=("alpha", "beta"), pulled=("alpha", "beta"), queue={"parallel": 1, "order": '["beta#2"]'}, fake=more)
    world.block("beta", 2)
    turn_until(world, lambda: "beta#2" in world.core.flights and "alpha#1" in {item.reference for item in world.core.store.ready()},
               "beta's step to hold the only slot while task 1 of alpha is ready")
    scene.since = next(item.since for item in world.core.store.ready() if item.reference == "alpha#1")


@when("the owner reads the queue")
def _reads_the_queue(scene):
    scene.queue = application.show_queue(context(scene.update))


@then("it lists task 1 of alpha with its title")
def _lists_it(scene):
    row = next(row for row in scene.queue["tasks"] if row["ref"] == "alpha#1")
    assert row["title"] == "task 1", row


@then(parsers.parse('its hold is "ready since <time>: no free slot"'))
def _hold(scene):
    row = next(row for row in scene.queue["tasks"] if row["ref"] == "alpha#1")
    assert row["hold"] == f"ready since {datetime.fromtimestamp(scene.since):%H:%M}: no free slot", row


# ---- the update

@given("the core runs and a step of task 1 is in flight")
def _step_in_flight(scene):
    world = pulled_world(scene, fake=more)
    world.block("alpha", 1)
    turn_until(world, lambda: "alpha#1" in world.core.flights, "the step of task 1 to be in flight")
    assert world.core.exit_code is None


@when("the daemon updates the checkout to a new commit")
def _daemon_updates(scene):
    world = scene.update
    world.move_code()
    world.wait_until(lambda: world.running.exit_code is not None, what="the daemon to update the checkout")
    scene.steps_before = len(world.core_steps("alpha"))


@then("the core starts no new step")
def _no_new_step(scene):
    world = scene.update
    for _ in range(3):
        world.advance(2)
        world.core.tick()
    assert world.core.exit_code is None
    assert len(world.core_steps("alpha")) == scene.steps_before


@then("when the step of task 1 ends the core exits to start again on the new code")
def _core_exits(scene):
    world = scene.update
    world.release("alpha", 1)
    turn_until(world, lambda: world.core.exit_code is not None, "the core to exit")
    assert world.core.exit_code == daemon.RESTART_CODE
    assert len(world.core_steps("alpha")) == scene.steps_before      # the step that ended made the task ready again; no step took it


# ---- the safety sweep

@given("tasks 1 and 2 of the repository alpha are begun and wait")
def _begun_and_wait(scene):
    world = scene.update = UpdateWorld(scene.tmp, repositories=("alpha",), pulled=(), fake=idle, safety_interval=100)
    for number in (1, 2):
        journal = inbox.Journal("alpha", str(number), world.state)
        journal.append({"step": "merge base", "result": "ok", "workflow": "task"})
    world.pull("alpha")
    world.start_core()
    drive_core(world, lambda: {"alpha#1", "alpha#2"} <= {s for _, _, s in world.steps} and not world.core.flights, "both tasks to be stepped and wait")
    assert world.core.store.ready() == []


@when("daemon.safety_interval passes")
def _safety_passes(scene):
    world = scene.update
    world.advance(world.safety_interval + 1)
    world.core.sweep(world.clock())


@then("tasks 1 and 2 are ready")
def _both_ready(scene):
    ready = {item.reference for item in scene.update.core.store.ready(scene.update.clock())}
    assert {"alpha#1", "alpha#2"} <= ready, ready


# ---- the daemon's scrub

@given("the worker of task 1 of the repository alpha has finished and its result is not recorded yet")
def _finished_unrecorded(scene):
    world = pulled_world(scene)
    drive(world, lambda: worker_runs(world, "alpha", 1) and not world.in_flight("alpha#1"), "the worker to run, its step settled")
    scene.handle, scene.scrubbed = world.worker("alpha", 1), []
    world.agent.pending_scrubs = lambda: [scene.handle]
    world.agent.scrub = lambda handle, data: scene.scrubbed.append(handle) or True
    world.agent.finish(scene.handle)


@when("the leftovers of runs are scrubbed")
def _core_scrubs(scene):
    core = scene.update.core
    core.leftovers_done = False
    jobs.scrub_leftovers(core)
    assert core.leftovers_done, "the core did not scrub"


@then("the run of the worker of task 1 is kept")
def _run_kept(scene):
    assert scene.scrubbed == []
    assert (scene.update.agent.home(scene.handle)).exists()


# ---- an open write

@given("a write of task 1 of the repository alpha is open since its answer was lost")
def _open_write(scene):
    world = pulled_world(scene, tap=True)
    world.world.remote["sp-1/work"] = "abc123"      # the push happened; its answer was lost
    op = scopes.Op("a" * 32, "alpha", "git", "push", ("branch:sp-1/work",), (0, "", 0), "digest", {"branch": "sp-1/work", "sha": "abc123"})
    ledger.admit(world.state, op, "alpha#1")
    scene.op = op
    scene.opened = datetime.fromisoformat(ledger.open_ops(world.state, "alpha")[0].at).timestamp()
    assert [found.op.id for found in ledger.open_ops(world.state, "alpha")] == [op.id]


@when("writes.recheck_after passes")
def _recheck_after(scene):
    world = scene.update
    after = world.daemon.value("writes.recheck_after")
    world.advance(max(0, scene.opened + after + 1 - world.clock()))
    world.tick()
    world.wait_until(lambda: not world.core.passing or all(f.done() for f in world.core.passing.values()), what="the core's jobs")


@then("the core reads the outcome of the write")
def _core_reads(scene):
    world = scene.update
    drive_core(world, lambda: ("core", "alpha", "branch_head") in world.calls, "the core to read the branch")
    assert ("daemon", "alpha", "branch_head") not in world.calls


@then("the write is settled")
def _settled(scene):
    world = scene.update
    drive_core(world, lambda: ledger.open_ops(world.state, "alpha") == [], "the write to be settled")
