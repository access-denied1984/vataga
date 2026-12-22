"""Steps of the `@task-1125` scenarios of `product/queue/daemon-death.feature`.

The daemon of the fake world holds no lock of its own: the test takes it as `daemon.serving` does and frees it when the daemon "dies".
The watcher is the real `orphans.watch` in a thread, on the world's clock; the test asks it for each look. The runs are real processes.
"""
import json
import threading
from contextlib import ExitStack

from pytest_bdd import given, then, when

from vataga.engine import daemon, orphans, processes
from tests.engine.pace import Pace
from tests.product.steps.lost_steps import entries, losses, real_worker, reap, steps_until_it_waits
from tests.product.steps.update_steps import drive, worker_runs, world_of


class Gone:
    """The lock a daemon holds and the watcher beside it."""

    def __init__(self, world):
        self.world, self.locks, self.stop, self.thread = world, ExitStack(), Pace(), None
        self.agents = {}                # handle -> (the adapter that started the run, its record)

    def serve(self):
        """A daemon takes its lock."""
        self.locks.enter_context(daemon.serving(self.world.state))

    def die(self):
        """The daemon is gone: nothing runs it and nobody holds the lock."""
        self.world.running.stop()
        self.locks.close()
        self.locks = ExitStack()

    def watch(self):
        world = self.world
        world.tmp.mkdir(parents=True, exist_ok=True)
        self.thread = threading.Thread(target=orphans.watch, args=(world.tmp / "machine.toml", world.state), kwargs=dict(
            roots=[world.tmp / "agents", world.tmp / "checks"], clock=world.clock, sleep=world.advance, stop=self.stop), daemon=True)
        self.thread.start()
        assert self.stop.looked.wait(10), "the watcher did not look"

    def look_after(self, seconds=0):
        self.world.advance(seconds)
        self.stop.look()

    def run(self, handle):
        agent, info = real_worker(self.world, handle)
        self.agents[handle] = (agent, info)
        return info

    def close(self):
        if self.thread is not None:
            self.stop.end(self.thread)
        self.locks.close()


def gone_of(scene, request):
    """The scenario's lock and watcher, ended with the scenario (a step takes its fixtures as it runs, so no autouse fixture sees `scene`)."""
    if getattr(scene, "gone", None) is None:
        scene.gone = Gone(scene.update)
        request.addfinalizer(scene.gone.close)
    return scene.gone


def grace(world):
    return world.daemon.value("daemon.orphan_grace") + 1


def alive(scene, handle):
    info = json.loads((scene.update.tmp / "agents" / handle / "agent.json").read_text())
    found = processes.owned(info["run_token"])
    try:
        return bool(found.fds)
    finally:
        found.close()


def stopped(scene, handle):
    gone = scene.gone
    agent, info = gone.agents[handle]
    reap(agent, handle, info["pid"])


def start_watching(scene, request):
    """The task's worker runs for real, under a daemon that holds its lock, with a watcher beside it."""
    world = scene.update
    gone = gone_of(scene, request)
    gone.serve()
    gone.watch()
    scene.handle = world.worker("alpha", 1)
    gone.run(scene.handle)
    return gone


# ---- a daemon that is gone

@given("the daemon dies and nobody holds the lock for longer than the grace")
def _dies(scene, request):
    gone = start_watching(scene, request)
    gone.die()
    gone.look_after()                                   # the watcher finds the lock free
    assert orphans.gone_since(daemon.folder(scene.update.state)) is not None
    assert alive(scene, scene.handle), "the runs go on within the grace"
    gone.look_after(grace(scene.update))
    stopped(scene, scene.handle)


@then("the journal of task 1 records the worker as lost because the daemon was gone")
def _lost_daemon_gone(scene):
    found = losses(scene.update, "worker")
    assert found and found[-1]["lost"] == "daemon gone" and found[-1]["handle"] == scene.handle, entries(scene.update)


@then("the journal of task 1 holds no stop")
def _no_stop(scene):
    found = [e for e in entries(scene.update) if e.get("action") == "stop" or "stopping" in e]
    assert found == []


@then("the round of task 1 has not ended")
def _round_goes_on(scene):
    assert [e for e in entries(scene.update) if "ended" in e] == []


# ---- a daemon that holds its lock

@given("the daemon holds its lock but has made no tick for longer than the grace")
def _holds(scene, request):
    gone = start_watching(scene, request)
    gone.look_after(grace(scene.update))                # nobody ticks; the lock is held


@when("the daemon is killed and a new daemon starts at once")
def _killed_and_started(scene):
    world, gone = scene.update, scene.gone
    gone.die()
    gone.serve()                                        # the next daemon takes the lock at once
    world.restart()
    steps_until_it_waits(world)
    gone.look_after()


@then("the worker of task 1 is not stopped")
def _not_stopped(scene):
    assert alive(scene, scene.handle)
    assert orphans.gone_since(daemon.folder(scene.update.state)) is None


# ---- the watcher after a second death

@given("the daemon died, its watcher saw it and a new daemon started")
def _died_once(scene, request):
    world = world_of(scene, ("alpha",))
    drive(world, lambda: worker_runs(world, "alpha", 1) and "alpha#1" not in world.daemon.busy, "the worker of task 1")
    gone = start_watching(scene, request)
    first = scene.handle
    gone.die()
    gone.look_after()
    gone.look_after(grace(world))
    stopped(scene, first)
    gone.serve()                                        # the new daemon
    world.restart()
    steps_until_it_waits(world)
    scene.handle = world.worker("alpha", 1)
    assert scene.handle != first and [e["lost"] for e in losses(world, "worker")] == ["daemon gone"]
    gone.run(scene.handle)


@when("the new daemon dies too and nobody holds the lock for longer than the grace")
def _dies_again(scene):
    gone = scene.gone
    gone.die()
    gone.look_after()
    assert alive(scene, scene.handle)
    gone.look_after(grace(scene.update))
    stopped(scene, scene.handle)


@then("the runs of the new daemon are stopped")
def _new_runs_stopped(scene):
    assert not alive(scene, scene.handle)
    assert (scene.update.tmp / "agents" / scene.handle / processes.STOPPED_BY).read_text() == processes.WATCHER


@then("the next daemon records them as lost because the daemon was gone")
def _next_records(scene):
    world = scene.update
    world.restart()
    steps_until_it_waits(world)
    found = losses(world, "worker")
    assert [e["lost"] for e in found] == ["daemon gone", "daemon gone"] and found[-1]["handle"] == scene.handle, entries(world)
