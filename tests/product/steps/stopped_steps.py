"""Restarted tasks at the daemon's queue boundary."""
import time

from pytest_bdd import given, then, when

from vataga.engine import application
from tests.product.steps.workflow_steps import journal, serve
from tests.product.steps.branch_steps import settings_with
from tests.product.world import REPOSITORY


@given("the queue takes tasks in the owner's order and task 2 is not named in it")
def order(scene):
    scene.ctx = serve(scene.tmp, loaded=settings_with('[queue]\ntake = "order"\norder = []\n'))
    scene.ctx.world.blockers[2] = []
    scene.ctx.world.queued = [2]


@given("task 2 was in work and the owner stopped it")
def stopped(scene):
    if scene.ctx is None:
        scene.ctx = serve(scene.tmp)
        scene.ctx.world.queued = [2]
    written = journal(scene.ctx, 2)
    written.append({"step": "take task", "result": "ok", "source": "engine"})
    written.append({"action": "stop", "aborted": [], "reason": "stopped by the owner", "source": "owner"})


@given("task 1 is open and blocks task 2")
def blocked(scene):
    assert scene.ctx.world.states[1] == "open" and scene.ctx.world.blockers[2] == [1]


@when("the owner restarts task 2")
def restart(scene):
    application.restart_task(scene.ctx, f"{REPOSITORY}#2")
    scene.ctx.daemon.poll()


@then("no agent was started for task 2")
def no_agent(scene):
    assert not [s for s in scene.ctx.engine.agent.starts if s[1] == 2]


@then("no slot is held for task 2")
def no_slot(scene):
    assert f"{REPOSITORY}#2" not in scene.ctx.daemon.busy
    assert not scene.ctx.daemon.flying.get(f"{REPOSITORY}#2", 0)


@then("the worker of task 2 is started")
def worker(scene):
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        scene.ctx.daemon.tick()
        if any(s[:2] == ("worker", 2) for s in scene.ctx.engine.agent.starts):
            return
        time.sleep(0.01)
    assert False, "worker did not start before the deadline"
