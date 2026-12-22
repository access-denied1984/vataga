"""Steps of the `@task-1293` scenarios of `product/dispatch/core.feature`: the end of a run is an event, and no finished run is a zombie.

The world is `tests/product/update_world.py`'s, its repository pulled: a real `Core` steps it a turn at a time, the clock the test's. The
check of a scenario is a real command (`CommandCheck`), the worker a real run only where a scenario kills its leader.
"""
import json
import os
import subprocess
import threading
from dataclasses import replace
from pathlib import Path

from pytest_bdd import given, parsers, then, when

from vataga.engine.adapters.command_check import CommandCheck
from vataga.engine.decisions import Wait
from vataga.engine.run import Outcome
from tests.product.patience import WAIT
from tests.product.steps.core_steps import drive_core, quiet
from tests.product.steps.lost_steps import REFERENCE, entries, lose, wait_for
from tests.product.steps.update_steps import drive, recorded, worker_starts
from tests.product.update_world import UpdateWorld


def zombie(pid):
    """Whether the process `pid` is a zombie: it ended and nobody collected it."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return False
    return stat[stat.rindex(")") + 2:].split()[0] == "Z"


# ---- a worker that ends

@when(parsers.parse('the worker ends with "{verdict}"'))
def _worker_ends_with(scene, verdict):
    """The agent has its result and wrote its `exit` file, as an adapter run does."""
    world = scene.update
    assert world.agent.verdicts.get(("worker", 1), ("done",))[0] == verdict
    scene.handle = world.worker("alpha", 1)
    scene.steps_before = world.core_steps("alpha").count(REFERENCE)
    world.agent.finish(scene.handle)
    (world.agent.home(scene.handle) / "exit").write_text("0")


@then("the step of task 1 that records the result starts within 2 seconds")
def _recorded_within_two_seconds(scene):
    world = scene.update
    for _ in range(2):
        world.advance(1)
        world.tick()
        quiet(world)
        world.tick()
        if world.core_steps("alpha").count(REFERENCE) > scene.steps_before:
            break
    assert world.core_steps("alpha").count(REFERENCE) > scene.steps_before, "no step began in two seconds"
    drive_core(world, lambda: recorded(world, "alpha", 1), "the result of the worker")


# ---- a check that finishes after the engine was made again

@given("the settings change, so the engine of the repository is made again")
def _engine_made_again(scene):
    """The core loads the settings again and connects anew: the engine it gets has a command runner of its own, and the old one is dropped
    with the process it started."""
    world = scene.update
    scene.old_runner = world.engine("alpha").command
    world.engines["alpha"] = replace(world.engine("alpha"), command=CommandCheck(state=scene.tmp / "checks"))
    scene.old_engine = world.core.cache.get("alpha")
    world.set_queue(parallel=3)
    world.advance(world.core.value("core.watch_interval"))
    world.tick()
    quiet(world)
    assert world.core.cache.get("alpha") is not scene.old_engine, "the core made the engine again"
    run = Path(scene.old_runner.state / scene.handle / "run.json")
    scene.pid = json.loads(run.read_text())["pid"]


@when("the check exits")
def _check_exits(scene):
    scene.go.touch()
    wait_for(lambda: (scene.old_runner.state / scene.handle / "exit").exists(), "the check to end")


@then("no process of the check is left as a zombie")
def _no_zombie(scene):
    world = scene.update
    drive_core(world, lambda: not zombie(scene.pid), "the leader of the check to be collected")
    assert not zombie(scene.pid)


@then("the result of the check of task 1 is recorded")
def _check_recorded(scene):
    world = scene.update
    drive_core(world, lambda: any(e.get("step") == "checks" and "result" in e for e in entries(world)), "the result of the check")


# ---- a step's own command

@given("the step of task 1 pushes its branch and the push fails")
def _push_fails(scene):
    """The step runs a command of its own and waits for its exit code. The command stands for `git push`: it fails once it is told to."""
    scene.pushing, scene.pushed, scene.go = threading.Event(), threading.Event(), threading.Event()

    def push(engine, ref):
        scene.child = subprocess.Popen(["sh", "-c", "read line; exit 1"], stdin=subprocess.PIPE)
        scene.pushing.set()
        scene.go.wait(WAIT)
        scene.code = scene.child.wait()
        scene.pushed.set()
        return Outcome(Wait("idle"), None, "", retry=False)
    world = scene.update = UpdateWorld(scene.tmp, repositories=("alpha",), pulled=("alpha",), fake=push)
    drive(world, scene.pushing.is_set, "the push to begin")


@when("the core reaps the leaders of the runs meanwhile")
def _core_reaps(scene):
    """The command has failed and nobody has collected it; the core looks at the leaders of its runs before the step does."""
    world = scene.update
    scene.child.stdin.close()
    os.waitid(os.P_PID, scene.child.pid, os.WEXITED | os.WNOWAIT)
    world.advance(world.core.value("core.watch_interval"))
    world.core.work()


@then("the step sees the push fail")
def _step_sees_it_fail(scene):
    scene.go.set()
    assert scene.pushed.wait(WAIT), "the step ended"
    assert scene.code == 1


# ---- a leader that is gone

@when("the leader of the worker is killed and leaves no exit code")
def _leader_killed(scene):
    scene.handle = scene.update.worker("alpha", 1)
    lose(scene.update, scene.handle)


@when("the run check comes")
def _run_check_comes(scene):
    world = scene.update
    starts = worker_starts(world, 1)
    world.advance(world.core.value("core.run_check_interval"))
    world.tick()
    drive_core(world, lambda: worker_starts(world, 1) > starts, "the worker to start again")
