"""Steps of the `@task-1291` scenarios of `product/dispatch/core.feature`.

A real `Core` (`vataga/dispatch/adapters/serve.py`) runs in process, a turn at a time, beside the real `Daemon` of the fake world of
`tests/product/update_world.py`. The step of a task is `run.step` where a scenario needs a task to go on, and a fake that returns at once where
it needs only to count the steps. The clock is the world's: a test moves it, and never waits for it.
"""
import re
from concurrent.futures import wait

from pytest_bdd import given, parsers, then, when

from vataga.dispatch.application.ready import record_event
from vataga.engine import inbox
from vataga.engine.decisions import Wait
from vataga.engine.journal import Journal
from vataga.engine.run import Outcome
from tests.product.steps import hold_notice_steps
from tests.product.steps.gone_steps import alive, grace, start_watching
from tests.product.steps.lost_steps import entries
from tests.product.steps.update_steps import drive, recorded, world_of, worker_runs
from tests.product.update_world import UpdateWorld


def idle(engine, ref):
    """A step that does nothing and waits for an event: what a scenario that only counts steps needs."""
    return Outcome(Wait("idle"), None, "", retry=False)


def two_repositories(scene, fake=idle, **kw):
    scene.update = UpdateWorld(scene.tmp, repositories=("alpha", "beta"), numbers={"alpha": 1, "beta": 1}, fake=fake, tap=True, **kw)
    return scene.update


def quiet(world):
    """Every thread of the daemon and of the core has ended its work: what a turn handed to a pool is done."""
    futures = [*world.daemon.busy.values(), *world.daemon.chatting.values()]
    for core in world.cores:
        futures += [*core.passing.values(), *(flight.future for flight in core.flights.values() if not flight.hung)]
    wait(futures, timeout=10)


def turns(world, count=3, seconds=6):
    """The daemon and the core each take `count` turns, the clock `seconds` further at each (the poll interval is 5)."""
    for _ in range(count):
        world.advance(seconds)
        world.tick()
        quiet(world)
        world.tick()


def drive_core(world, predicate, what, timeout=10):
    """Turns of the world, the clock 2 seconds further at each (past `core.watch_interval`), until the predicate holds."""
    import time
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        world.advance(2)
        world.tick()
        quiet(world)
        if predicate():
            return
        time.sleep(0.005)
    raise AssertionError(f"timed out waiting for {what}")


def worker_results(world):
    return [e for e in entries(world) if e.get("step") == "worker" and e.get("result") == "done"]


# ---- a pulled repository is stepped by the core and read by nobody else

@given("the repositories alpha and beta each have a queued task")
def _queued(scene):
    two_repositories(scene)


@given(parsers.parse('the settings of alpha say core = "pull"'))
def _alpha_pulled(scene, monkeypatch):
    if getattr(scene, "update", None) is None:      # a scenario that has only this: the core serves alpha from the start
        from tests.product.steps.hook_steps import hooked_world
        hooked_world(scene, monkeypatch)
        return
    world = scene.update
    world.pull("alpha")
    world.daemon.reload(force=True)
    world.start_core()


@when("the daemon and the core each run for a while")
def _run_a_while(scene):
    turns(scene.update)


@then("the core found and stepped task 1 of alpha")
def _core_stepped(scene):
    world = scene.update
    assert world.core_steps("alpha") == ["alpha#1"]
    assert [kind for _, _, kind, reference, _, _ in world.core.store.events() if reference == "alpha#1"] == ["read"]


@then("the daemon stepped task 1 of beta")
def _daemon_stepped(scene):
    assert ("daemon", "beta", "beta#1") in scene.update.steps


@then("the daemon made no request for alpha and stepped nothing of it")
def _daemon_left_alpha(scene):
    world = scene.update
    assert [call for call in world.calls if call[:2] == ("daemon", "alpha")] == []
    assert [step for step in world.steps if step[:2] == ("daemon", "alpha")] == []
    assert [call for call in world.calls if call[:2] == ("core", "beta")] == []      # nor does the core touch what is the daemon's


# ---- a repository taken back from the core

@given("task 1 of alpha was begun by the core and waits for its worker")
def _begun_by_the_core(scene):
    world = scene.update = UpdateWorld(scene.tmp, repositories=("alpha",), pulled=("alpha",), tap=True)
    drive(world, lambda: worker_runs(world, "alpha", 1) and not world.in_flight("alpha#1"), "the worker of task 1 to run, its step settled")
    scene.handle = world.worker("alpha", 1)
    assert world.core.store.lease("alpha#1") is not None, "the core holds the task while its worker runs"
    assert (world.agent.home(scene.handle) / "core").exists(), "the run is marked as the core's"
    assert world.daemon.looped() == []


@when('the owner removes core = "pull" from the settings of alpha')
def _unpull(scene):
    world = scene.update
    scene.core_steps = len(world.core_steps("alpha"))
    world.unpull("alpha")


@when("the core and the daemon each run for a while")
def _each_runs(scene):
    """A while is long enough for the worker to end: the daemon steps a task whose agent runs only to record its end."""
    world = scene.update
    world.agent.finish(scene.handle)
    for _ in range(3):
        world.advance(world.poll_interval + 1)
        world.core.tick()
        world.running.tick()
        quiet(world)


@then("the daemon steps task 1 of alpha from its journal")
def _daemon_steps_it(scene):
    assert ("daemon", "alpha", "alpha#1") in scene.update.steps


@then("the core steps nothing of alpha")
def _core_steps_nothing(scene):
    assert len(scene.update.core_steps("alpha")) == scene.core_steps


@then("the core holds no lease of alpha and no run of task 1 is marked as the core's")
def _core_holds_nothing(scene):
    world = scene.update
    assert world.core.store.leases() == []
    assert [home for home in (world.tmp / "runs").glob("*/core")] == []


# ---- the daemon's death

@given("task 1 of the pulled repository alpha is in work and its worker runs")
def _pulled_in_work(scene, request):
    world = scene.update = UpdateWorld(scene.tmp, repositories=("alpha",), pulled=("alpha",))
    drive(world, lambda: worker_runs(world, "alpha", 1) and not world.in_flight("alpha#1"), "the worker of task 1 to run, its step settled")
    start_watching(scene, request)                  # the daemon's lock, the watcher and the real processes of the worker
    world.advance(2)
    world.tick()                                    # the core looks at the run and marks it
    assert (world.agent.home(scene.handle) / "core").exists()


@when("the daemon dies and nobody holds its lock for longer than daemon.orphan_grace")
def _daemon_dies(scene):
    gone, world = scene.gone, scene.update
    gone.die()
    gone.look_after()
    gone.look_after(grace(world))


@then("the worker of task 1 still runs")
def _worker_still_runs(scene):
    if getattr(scene, "gone", None) is not None:
        assert alive(scene, scene.handle)
    else:
        assert worker_runs(scene.update, "alpha", 1)


# ---- a pulled repository that is not handed over

@given('the settings of alpha say core = "pull" and do not say engine = "new"')
def _not_handed_over(scene):
    scene.tmp.mkdir(parents=True, exist_ok=True)
    (scene.tmp / "machine.toml").write_text("")
    (scene.tmp / "engine.toml").write_text('[repositories.alpha]\ncore = "pull"\n')


@then(parsers.re(r'they are refused with "(?P<message>.*)"'))
def _refused_with(scene, message):
    assert scene.refused is not None, "the settings loaded"
    assert message.replace('\\"', '"') in str(scene.refused)


# ---- a restart of the core stops nothing

@when("the core is killed")
def _killed(scene):
    world = scene.update
    scene.before = world.core.store.lease("alpha#1")
    world.kill_core()


@when("a new core starts at once")
def _started_again(scene):
    scene.update.start_core()


@then("the new core holds the lease of task 1 without waiting for it to expire")
def _holds_the_lease(scene):
    world, before = scene.update, scene.before
    lease = world.core.store.lease("alpha#1")
    assert lease.executor == world.core.executor and lease.executor.epoch > before.executor.epoch
    assert lease.since == before.since and lease.until > world.clock(), "the lease was taken back, not waited for"


@when("the worker ends")
def _worker_ends(scene):
    world = scene.update
    world.agent.finish(world.worker("alpha", 1))


@then("the result of the worker of task 1 is recorded once")
def _recorded_once(scene):
    world = scene.update
    drive_core(world, lambda: recorded(world, "alpha", 1), "the result of the worker")
    turns(world, 3, 2)                              # more turns of both: nothing records it twice
    assert len(worker_results(world)) == 1


@given("task 1 is in work and its worker has finished")
def _worker_finished(scene):
    world = world_of(scene, ("alpha",))
    drive(world, lambda: worker_runs(world, "alpha", 1) and not world.in_flight("alpha#1"), "the worker of task 1 to run, its step settled")
    world.agent.finish(world.worker("alpha", 1))


@given("task 2 has ended")
def _task_two_ended(scene):
    journal = Journal("alpha", "2", scene.update.state)
    for entry in ({"workflow": "task", "source": "engine"}, {"step": "merge", "result": "ok"}, {"ended": "delivered"},
                  {"step": "cleanup", "result": "ok"}):
        journal.append(entry)


@when("the store of the core is removed")
def _store_removed(scene):
    world = scene.update
    world.kill_core()
    for file in (world.state / "core").glob("core.db*"):
        file.unlink()


@when("a new core starts")
def _new_core(scene):
    scene.update.start_core()


def ready_now(world):
    return [item.reference for item in world.core.store.ready(world.clock())]


@then("task 1 is ready")
def _task_1_ready(scene):
    assert "alpha#1" in ready_now(scene.update)


@then("task 2 is not ready")
def _task_2_not_ready(scene):
    assert "alpha#2" not in ready_now(scene.update)


@then("the result of the worker of task 1 is recorded")
def _recorded(scene):
    world = scene.update
    drive_core(world, lambda: recorded(world, "alpha", 1), "the result of the worker")


# ---- an event makes a task ready once

@given("task 1 is queued and no slot is free")
def _queued_no_slot(scene):
    world = scene.update = UpdateWorld(scene.tmp, repositories=("alpha",), pulled=("alpha",), fake=idle, queue={"parallel": 1})
    world.world.labels[1] = "backlog"               # not queued yet: another task holds the one slot first
    world.block("alpha", 2)
    record_event(world.core.store, "hook", "alpha", "alpha#2", {}, world.clock())
    world.tick()
    assert "alpha#2" in world.core.flights
    world.world.labels[1] = "queue"
    turns(world, 2)
    assert [item.reference for item in world.core.store.ready()] == ["alpha#1"]


@when("three deliveries for task 1 come")
def _deliveries(scene):
    world = scene.update
    for number in range(3):
        record_event(world.core.store, "hook", "alpha", "alpha#1", {"delivery": number}, world.clock())


@when("a slot becomes free")
def _slot_free(scene):
    world = scene.update
    world.release("alpha", 2)
    turns(world, 3, 1)


@then("task 1 is stepped once")
def _stepped_once(scene):
    assert scene.update.core_steps("alpha").count("alpha#1") == 1


@given("the step of task 1 returns a wait that is due in 120 seconds")
def _wait_due(scene):
    holder = []
    world = scene.update = UpdateWorld(scene.tmp, repositories=("alpha",), pulled=("alpha",), fake=lambda engine, ref: Outcome(
        Wait("source busy"), None, "source busy", retry_at=holder[0].clock() + 120))
    holder.append(world)
    drive(world, lambda: world.core_steps("alpha") == ["alpha#1"] and not world.in_flight("alpha#1"), "the step of task 1")
    world.tick()


@when(parsers.re(r"(?P<seconds>\d+) (?:more )?seconds? pass(?:es)?"))
def _seconds_pass(scene, seconds):
    scene.update.advance(int(seconds))


@then("task 1 is not ready")
def _not_ready(scene):
    assert "alpha#1" not in ready_now(scene.update)


# ---- a step that hangs

@given("queue.parallel is 1")
def _parallel_one(scene):
    if getattr(scene, "update", None) is None:      # a scenario that steps tasks itself (`budget_steps`) reads the number from the scene
        scene.parallel = 1
        return
    scene.update.set_queue(parallel=1)


@given("the step of task 1 of alpha does not end")
def _step_does_not_end(scene):
    """The core serves both repositories (a core with none pulled does nothing); the first step it takes is the one that never ends."""
    world = scene.update
    world.block("alpha", 1)
    world.pull("alpha", "beta")
    world.daemon.reload(force=True)
    world.start_core()
    scene.started = world.clock()
    drive(world, lambda: "alpha#1" in world.core.flights, "the step of task 1 of alpha in flight", timeout=10)


@when("core.step_timeout passes")
def _timeout_passes(scene):
    world = scene.update
    world.advance(world.core.value("core.step_timeout"))
    world.tick()
    quiet(world)
    world.tick()


@then(parsers.parse('the inbox holds the notice "{text}"'))
def _inbox_holds(scene, text):
    if hasattr(scene, "hold_plan"):     # a scenario of the notices of holds (run-ended.feature)
        return hold_notice_steps.holds_notice(scene, text)
    world = scene.update
    items = [item for item in inbox.listing(world.state, world.engines.get, lambda reference: None) if item.id == "0"]
    pattern = re.escape(text).replace(re.escape("<node>"), ".+")
    assert [item.step for item in items if re.fullmatch(pattern, item.step)], [item.step for item in items]


@then("task 1 of beta is stepped")
def _beta_stepped(scene):
    assert "beta#1" in scene.update.core_steps()


@then("no other executor takes task 1 of alpha")
def _nobody_takes(scene):
    world = scene.update
    ttl = world.core.value("lease.ttl")
    for _ in range(7):                              # more than the ttl: the hung step's lease is renewed meanwhile
        world.advance(ttl / 3 + 1)
        world.tick()
    lease = world.core.store.lease("alpha#1")
    assert lease is not None and lease.executor == world.core.executor and lease.until > world.clock()
    assert world.core_steps("alpha").count("alpha#1") == 1
    assert "alpha#1" in world.core.store.hung()


@then("its outcome is recorded and the notice is closed")
def _outcome_recorded(scene):
    world = scene.update
    assert "alpha#1" not in world.core.flights and world.core.store.hung() == {}
    assert world.core.store.lease("alpha#1") is None, "its outcome was applied: the lease is let go"
    items = [item for item in inbox.listing(world.state, world.engines.get, lambda reference: None) if item.id == "0"]
    assert items == []
    assert any(e.get("step") == "step hung" and e.get("result") == "ended" for e in Journal("alpha", 0, world.state).read())
