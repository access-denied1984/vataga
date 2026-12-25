"""Steps of the `@task-1298` scenarios of `product/dispatch/core.feature` on what an earlier release left behind, and on a core that is gone.

The watcher of an earlier release is stood in for by a process of its own that holds its lock and stops the runs not marked as the core's; it
reads its time from a file, so that a test moves it and never waits for its grace. The worker it could stop is a real process.
"""
import os
import subprocess
import sys
import time
from pathlib import Path

from pytest_bdd import given, then, when

from vataga.engine import daemon, orphans, processes
from tests.product.steps.core_steps import drive_core, turns
from tests.product.steps.door_steps import pulled_machine
from tests.product.steps.lost_steps import entries, real_worker, reap
from tests.product.steps.update_steps import worker_runs
from tests.product.update_world import UpdateWorld

WATCHER = """
import sys, time
from pathlib import Path
from vataga.engine import orphans, processes
folder, agents, clock, grace = sys.argv[1:]
since = float(Path(clock).read_text())
with orphans.held(folder):
    print("watching", flush=True)
    while True:
        if float(Path(clock).read_text()) - since > float(grace):
            for home in Path(agents).glob("*"):
                if not (home / orphans.CORE).exists() and processes.launch_info(home).get("run_token"):
                    (home / processes.STOPPED_BY).write_text(processes.WATCHER)
                    processes.stop_run({**processes.launch_info(home), "home": home}, True, time.time())
        time.sleep(0.02)
"""
GRACE = 600         # the shipped wait of that release


def set_time(path, seconds):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(repr(seconds))
    os.replace(temporary, path)


def begun_earlier(scene, request):
    """Task 1's worker runs for real and no core is left: the run has no mark, as one an earlier release started."""
    world = scene.update
    world.start_core()
    drive_core(world, lambda: worker_runs(world, "alpha", 1) and not world.in_flight("alpha#1"), "the worker of task 1 to run")
    scene.handle = world.worker("alpha", 1)
    agent, info = real_worker(world, scene.handle)
    scene.real = agent

    def end():
        agent.stop(scene.handle, force=True)
        reap(agent, scene.handle, info["pid"])
    request.addfinalizer(end)
    world.kill_core()
    (agent.state / scene.handle / orphans.CORE).unlink(missing_ok=True)


def no_run_stopped(scene):
    assert worker_runs(scene.update, "alpha", 1)
    assert not (scene.real.state / scene.handle / processes.STOPPED_BY).exists()


@given("the watcher of an earlier release still runs")
def _earlier_watcher(scene, request):
    world = scene.update = UpdateWorld(scene.tmp, repositories=("alpha",), pulled=("alpha",), core=False)
    begun_earlier(scene, request)
    scene.watcher_clock = world.tmp / "watcher.clock"
    set_time(scene.watcher_clock, world.clock())
    root = Path(__file__).resolve().parents[3]
    watcher = scene.watcher = subprocess.Popen(
        [sys.executable, "-c", WATCHER, str(daemon.folder(world.state)), str(world.tmp / "agents"), str(scene.watcher_clock), str(GRACE)],
        env={**os.environ, "PYTHONPATH": str(root)}, cwd=root, stdout=subprocess.PIPE, text=True)

    def end():
        watcher.kill()
        watcher.wait()
    request.addfinalizer(end)
    assert watcher.stdout.readline() == "watching\n"


@when("the core starts and serves for longer than the watcher waited")
def _core_serves(scene):
    world = scene.update
    world.start_core()
    world.advance(GRACE + 1)
    set_time(scene.watcher_clock, world.clock())
    turns(world, 2)


@then("no watcher is left")
def _no_watcher(scene):
    assert scene.watcher.wait(timeout=5) is not None
    with orphans.held(daemon.folder(scene.update.state)) as free:
        assert free


@when("the core is killed and none runs for 2 hours")
def _gone_for_hours(scene):
    world = scene.update
    world.kill_core()
    world.advance(2 * 3600)


@when("the worker ends and a new core starts")
def _ends_and_starts(scene):
    world = scene.update
    world.agent.finish(world.worker("alpha", 1))
    world.start_core()


# ---- the unit of the daemon

@given("the machine has the unit of the daemon of an earlier release, enabled and running")
def _daemon_unit(scene, monkeypatch, request):
    pulled_machine(scene, monkeypatch)
    begun_earlier(scene, request)
    scene.units = scene.tmp / "units"
    scene.units.mkdir(exist_ok=True)
    (scene.units / daemon.UNIT).write_text("[Service]\nExecStart=vataga engine daemon\n")
    scene.systemctl = []
    monkeypatch.setattr(daemon, "systemctl", lambda *args: scene.systemctl.append(args))


@then("the unit of the daemon is stopped, disabled and removed")
def _unit_gone(scene):
    assert scene.systemctl == [("disable", "--now", daemon.UNIT), ("daemon-reload",)]
    assert not (scene.units / daemon.UNIT).exists()
    assert (scene.units / daemon.CORE_UNIT).is_file()


@then("the journal of task 1 holds no stop")
def _no_stop(scene):
    assert [e for e in entries(scene.update) if e.get("action") == "stop" or "stopping" in e] == []


@then("no run was stopped")
def _no_run_stopped(scene):
    no_run_stopped(scene)
    _no_stop(scene)
