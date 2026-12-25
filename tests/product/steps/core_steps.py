"""Steps of the `@task-1291` scenarios of `product/dispatch/core.feature`.

A real `Core` (`vataga/dispatch/adapters/serve.py`) runs in process, a turn at a time, beside the real `Daemon` of the fake world of
`tests/product/update_world.py`. The step of a task is `run.step` where a scenario needs a task to go on, and a fake that returns at once where
it needs only to count the steps. The clock is the world's: a test moves it, and never waits for it.
"""
import os
import re
from concurrent.futures import wait

from pytest_bdd import given, parsers, then, when

from vataga.dispatch.application.ready import record_event
from vataga.engine import inbox, settings
from vataga.engine.decisions import Wait
from vataga.engine.journal import Journal
from vataga.engine.run import Outcome
from tests.product.steps import hold_notice_steps
from tests.product.steps.lost_steps import alive, entries, real_worker, reap
from tests.product.steps.update_steps import drive, recorded, world_of, worker_runs
from tests.product.update_world import UpdateWorld


def idle(engine, ref):
    """A step that does nothing and waits for an event: what a scenario that only counts steps needs."""
    return Outcome(Wait("idle"), None, "", retry=False)


def two_repositories(scene, fake=idle, **kw):
    scene.update = UpdateWorld(scene.tmp, repositories=("alpha", "beta"), numbers={"alpha": 1, "beta": 1}, fake=fake, pulled=(), tap=True, **kw)
    return scene.update


def quiet(world):
    """Every thread of the core has ended its work: what a turn handed to a pool is done."""
    futures = []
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


@given("the core serves alpha")
def _alpha_pulled(scene, monkeypatch):
    if getattr(scene, "update", None) is None:      # a scenario that has only this: the core serves alpha from the start
        from tests.product.steps.hook_steps import hooked_world
        hooked_world(scene, monkeypatch)
        return
    world = scene.update
    world.pull("alpha")
    world.daemon.reload(force=True)
    world.start_core()


@then("the core found and stepped task 1 of alpha")
def _core_stepped(scene):
    world = scene.update
    assert world.core_steps("alpha") == ["alpha#1"]
    assert [kind for _, _, kind, reference, _, _ in world.core.store.events() if reference == "alpha#1"] == ["read"]


# ---- every repository that is handed over is served

@given("alpha and beta are handed over and their settings do not say core")
def _say_nothing_of_the_core(scene):
    assert "core =" not in (scene.update.tmp / "engine.toml").read_text()
    scene.update.start_core()


@when("the core runs for a while")
def _the_core_runs(scene):
    turns(scene.update)


@then("the core found and stepped task 1 of beta")
def _core_stepped_beta(scene):
    world = scene.update
    assert world.core_steps("beta") == ["beta#1"]
    assert [kind for _, _, kind, reference, repository, _ in world.core.store.events() if (repository, reference) == ("beta", "beta#1")] == ["read"]


# ---- a key that went with the loop of the daemon

KEYS = {"repositories.alpha.core": ("repository_extra", 'core = "pull"\n'), "daemon.orphan_grace": ("engine_extra", "[daemon]\norphan_grace = 5\n")}


@given(parsers.parse("the settings still say {key}"))
def _still_say(scene, key):
    attribute, text = KEYS[key]
    world = scene.update = UpdateWorld(scene.tmp, repositories=("alpha",), pulled=(), core=False, code=False)
    if attribute == "engine_extra":      # the world's `[daemon]` table is written already
        text = text.removeprefix("[daemon]\n")
        world.write_settings()
        file = world.tmp / "engine.toml"
        file.write_text(file.read_text().replace("[daemon]\n", "[daemon]\n" + text))
        world.write_settings = lambda: None
    else:
        setattr(world, attribute, text)
        world.write_settings()
    scene.key = key


@when("the core starts and later reads the settings again")
def _starts_and_reads_again(scene):
    world, scene.said, scene.refused = scene.update, [], None
    try:
        world.log = scene.said.append
        world.start_core()
        file = world.tmp / "engine.toml"
        stamp = file.stat().st_mtime_ns + 10 ** 9
        file.write_text(file.read_text() + "\n# written again\n")
        os.utime(file, ns=(stamp, stamp))
        world.turn()
    except settings.SettingsError as error:
        scene.refused = error


@then(parsers.re(r"the log of the core says once that (?P<key>\S+) does nothing and can be removed"))
def _says_once(scene, key):
    said = [line for line in scene.said if key in line and "does nothing and can be removed" in line]
    assert len(said) == 1, scene.said


# ---- a repository taken back from the core

# ---- the daemon's death

@given("task 1 of the repository alpha is in work and its worker runs")
def _pulled_in_work(scene, request):
    world = scene.update = UpdateWorld(scene.tmp, repositories=("alpha",), pulled=("alpha",))
    drive(world, lambda: worker_runs(world, "alpha", 1) and not world.in_flight("alpha#1"), "the worker of task 1 to run, its step settled")
    scene.handle = world.worker("alpha", 1)
    agent, info = real_worker(world, scene.handle)      # real processes: what stops them is the seam checked

    def end():
        agent.stop(scene.handle, force=True)
        reap(agent, scene.handle, info["pid"])
    request.addfinalizer(end)
    scene.real = agent
    world.advance(2)
    world.tick()                                    # the core looks at the run and marks it
    assert (world.agent.home(scene.handle) / "core").exists()


@then("the worker of task 1 still runs")
def _worker_still_runs(scene):
    if getattr(scene, "real", None) is not None:
        assert alive(scene, scene.handle)
    else:
        assert worker_runs(scene.update, "alpha", 1)


# ---- a pulled repository that is not handed over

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
    if getattr(scene, "update", None) is None:      # a scenario that steps tasks itself (`budget_steps`) has no core to set it on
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
