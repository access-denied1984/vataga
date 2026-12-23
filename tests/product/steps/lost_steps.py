"""Steps of the `@task-1124` scenarios of `product/queue/daemon-death.feature`.

A real `Daemon` over the shared fake world dispatches and settles the steps. A run the test kills is made of real processes (an
`AdapterAgent` or the `CommandCheck` of the engine), so what is recorded comes from the engine's own reading of them.
"""
import json
import os
import signal
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from pytest_bdd import given, parsers, then, when

from vataga.engine import application, processes
from vataga.engine.adapters.command_check import CommandCheck
from vataga.engine.agent import FINISHED, RUNNING
from vataga.engine.daemon import failures
from tests.engine import shell_agent
from tests.product.patience import WAIT
from tests.product.steps.start_steps import start_new_daemon
from tests.product.steps.update_steps import drive, worker_runs
from tests.product.steps.workflow_steps import journal
from tests.product.update_world import UpdateWorld

REFERENCE = "alpha#1"
NODE = "run it"
RUN_LIFE = 3600      # seconds the sleeping process of a real run lives: a left one must not end by itself while a check looks for it
COMMAND_NODE = ('[workflows.task.nodes."close replaced PR"]\nnext = "run it"\n'
                '[workflows.task.nodes."run it"]\nkind = "command"\nrun = ["sleep", "%d"]\nrepeat = "safe"\n'
                'passes = ["ok"]\nnext = "worker"\n') % RUN_LIFE


@pytest.fixture(autouse=True)
def nothing_left_running():
    """The scenes of the test (`scene` adds itself; other tests have none): the processes of their runs end with it.

    A step takes `scene` as it runs, so this fixture cannot look for it. It is set up before `scene` and `monkeypatch`, so it kills
    after the world stopped, when nothing starts a run, and with the real `environ_of`.
    """
    scenes = []
    yield scenes
    for world in [scene.update for scene in scenes if getattr(scene, "update", None) is not None]:
        for home in (*world.tmp.glob("agents/*"), *world.tmp.glob("checks/*")):
            info = processes.launch_info(home)
            if "run_token" not in info:
                continue
            kill_run(info)


def kill_run(info):
    """Every process of the run is killed, looked for until none is found: one that was being forked or was in the middle of an exec
    during a look is found by a later one."""
    empty, end = 0, time.monotonic() + WAIT
    while empty < 3 and time.monotonic() < end:
        found = processes.owned(info["run_token"], processes.launch_start(info), info.get("token_env", processes.TOKEN_ENV))
        empty = 0 if found.fds else empty + 1       # an uncertain look counts: another program's process may stay unreadable for good
        for fd in found.fds:
            try:
                signal.pidfd_send_signal(fd, signal.SIGKILL)
            except ProcessLookupError:
                pass
        found.close()
        time.sleep(0.02)


def entries(world):
    return world.daemon.journal(world.engine("alpha"), world.ref("alpha", 1)).read()


def inbox_of(scene):
    """The context the inbox is read through: the update world's, else the one a step of the fake world made."""
    return context(scene.update) if getattr(scene, "update", None) is not None else scene.ctx


def starts(world, step):
    return [e["handle"] for e in entries(world) if e.get("started") == step and e.get("handle")]


def steps_until_it_waits(world):
    """Turns of the daemon, each past the poll interval, until the journal stops growing and no step is in flight."""
    quiet, size = 0, -1
    for _ in range(300):
        world.advance(world.daemon.value("daemon.poll_interval") + 1)
        world.tick()
        world.wait_until(lambda: all(future.done() for future in list(world.daemon.busy.values())), what="the steps to end")
        world.tick()
        time.sleep(0.02)
        quiet = quiet + 1 if len(entries(world)) == size and not world.daemon.busy else 0
        size = len(entries(world))
        if quiet >= 4:
            return
    raise AssertionError(f"the task did not settle: {entries(world)[-10:]}")


# ---- the processes of a run

def real_worker(world, handle, env=None):
    """The run `handle` of the fake agent becomes a real one: a wrapper, a shell and a sleep under the run's token; with `env`
    with live-check values."""
    agent = shell_agent.agent(world.tmp / "agents")
    folder = next(e["folder"] for e in entries(world) if e.get("handle") == handle)
    shell_agent.start(agent, folder, f"sleep {RUN_LIFE}; :", handle=handle, env=env)
    world.agent.real[handle] = agent
    info = json.loads((agent.state / handle / "agent.json").read_text())
    wait_for(lambda: len(descendants(info["pid"])) >= 2, "the processes of the worker")
    return agent, info


def descendants(pid):
    try:
        children = [int(p) for p in Path(f"/proc/{pid}/task/{pid}/children").read_text().split()]
    except OSError:
        return []
    return [found for child in children for found in (child, *descendants(child))]


def wait_for(condition, what):
    end = time.monotonic() + WAIT
    while not condition():
        assert time.monotonic() < end, f"timed out waiting for {what}"
        time.sleep(0.01)


def kill(pids):
    for pid in pids:
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def reap(runner, handle, pid):
    wait_for(lambda: processes.process_start(pid) is None, "the leader to end")
    processes.LEADERS[handle].wait()


def lose(world, handle):
    """Every process of the run is killed: it leaves no exit code."""
    agent, info = real_worker(world, handle)
    kill([info["pid"], *descendants(info["pid"])])
    reap(agent, handle, info["pid"])


def orphan_child(scene, env=None):
    """The leader of the worker is killed; its children go on."""
    world = scene.update
    scene.handle = world.worker("alpha", 1)
    agent, info = real_worker(world, scene.handle, env)
    scene.children = descendants(info["pid"])
    kill([info["pid"]])
    reap(agent, scene.handle, info["pid"])


# ---- the worker

@when("the process of the worker is killed and leaves no exit code")
def _killed(scene):
    if getattr(scene, "run", None) is not None:      # a worker run of the adapter steps (a Hermes turn that named its session)
        scene.run.kill()
        return
    scene.handle = scene.update.worker("alpha", 1)
    lose(scene.update, scene.handle)


@when("the worker is killed by a signal and its exit code is 137")
def _killed_137(scene):
    world = scene.update
    scene.handle = world.worker("alpha", 1)
    agent, info = real_worker(world, scene.handle)
    kill(descendants(info["pid"]))
    reap(agent, scene.handle, info["pid"])
    assert (agent.state / scene.handle / "exit").read_text() == "137"


@given("the leader of the worker is gone but a child process of it still runs")
def _child_runs(scene):
    orphan_child(scene)


@given("the leader of the worker is gone but a child process of it runs whose owner cannot be told")
def _child_unknown(scene, monkeypatch):
    orphan_child(scene, env={"LC_TOKEN": "a-value"})
    real = processes.environ_of

    def environ_of(pid):
        if pid in scene.children:
            raise PermissionError(pid)
        return real(pid)
    monkeypatch.setattr(processes, "environ_of", environ_of)


@when("the daemon steps task 1")
def _steps(scene):
    steps_until_it_waits(scene.update)


@when("the daemon steps task 1 three times")
def _three_times(scene):
    world = scene.update
    for _ in range(3):
        before = len([e for e in entries(world) if e.get("error") == "worker"])
        drive(world, lambda: (world.advance(world.daemon.value("daemon.poll_interval") + 1),
                              len([e for e in entries(world) if e.get("error") == "worker"]) > before)[1], "a step of task 1")
    world.wait_until(lambda: any(e.get("asked") for e in entries(world)), what="the question")
    scene.ctx = context(world)          # the inbox steps read it


def losses(world, step):
    return [e for e in entries(world) if e.get("aborted") == step and e.get("lost")]


@then("the journal of task 1 records the worker as lost because its process was gone")
def _worker_lost(scene):
    found = losses(scene.update, "worker")
    assert found and found[-1]["lost"] == "process gone" and found[-1]["handle"] == scene.handle, entries(scene.update)


@then("the worker of task 1 is started again")
@then("then the worker of task 1 is started again")
def _started_again(scene):
    world = scene.update
    assert world.worker("alpha", 1) != scene.handle, entries(world)
    assert world.agent.poll(world.worker("alpha", 1)) == RUNNING


@then("the journal of task 1 holds no failed result of the worker")
def _no_failed(scene):
    if getattr(scene, "update", None) is None:      # the engine's fake world (`run_ended_steps`)
        assert [e for e in journal(scene.ctx).read() if e.get("step") == "worker" and e.get("result") == "failed"] == []
        return
    before = getattr(scene, "failed_before", 0)
    assert len([e for e in entries(scene.update) if e.get("step") == "worker" and e.get("result") == "failed"]) == before


@then("the child process of the worker is stopped")
def _child_stopped(scene):
    assert scene.children and all(processes.process_start(pid) is None for pid in scene.children)


@given("the worker of task 1 was lost 4 times in a row and its run is lost again")
def _lost_four_times(scene):
    world = scene.update = UpdateWorld(scene.tmp)
    drive(world, lambda: worker_runs(world, "alpha", 1), "the worker")
    for turn in range(5):
        handle = world.worker("alpha", 1)
        lose(world, handle)
        if turn < 4:
            drive(world, lambda: (world.advance(world.poll_interval + 1), world.worker("alpha", 1) != handle and not world.daemon.busy)[1], "the next run")
    assert len(losses(world, "worker")) == 4
    scene.ctx = context(world)          # the inbox steps read it
    scene.handle = world.worker("alpha", 1)


@given("the worker of task 1 failed twice and its run is now lost")
def _failed_twice(scene):
    world = scene.update = UpdateWorld(scene.tmp)
    world.agent.verdicts[("worker", 1)] = ("failed", {})
    drive(world, lambda: worker_runs(world, "alpha", 1), "the worker")
    for _ in range(2):
        handle = world.worker("alpha", 1)
        world.agent.finish(handle)
        drive(world, lambda: (world.advance(world.poll_interval + 1), world.worker("alpha", 1) != handle and not world.daemon.busy)[1], "the next run")
    scene.failed_before = 2
    assert failures(entries(world), "worker") == 2
    scene.handle = world.worker("alpha", 1)
    lose(world, scene.handle)


@then(parsers.parse('the inbox holds no question "{text}" of task 1'))
def _no_question(scene, text):
    asked = journal(scene.ctx).read() if getattr(scene, "update", None) is None else entries(scene.update)
    assert [e for e in asked if e.get("asked") == text] == []


@then("the inbox holds no question of task 1")
def _no_questions(scene):
    assert [item for item in application.list_inbox(inbox_of(scene)) if item["ref"] == (REFERENCE if getattr(scene, "update", None) is not None else f"{scene.ctx.repository}#1")] == []


def context(world):
    return SimpleNamespace(daemon=world.daemon, loaded=world.daemon.loaded, engine=world.engine("alpha"), world=world.world,
                           repository="alpha")


# ---- the check

def check_world(scene, command):
    runner = CommandCheck(state=scene.tmp / "checks")
    scene.update = world = UpdateWorld(scene.tmp, command=runner, pulled=("alpha",) if scene.feature == "core.feature" else (),
                                       repository_extra=f"checks_from = \"command\"\ncheck = {json.dumps(command)}\n")
    for turn in range(300):
        if turn % 5 == 0:       # the clock moves on only now and then: a read of the pass is fresh for a poll interval, and the step that waited for it must run within it
            world.advance(world.poll_interval + 1)
        world.tick()
        for role, _, handle in list(world.agent.starts):
            if world.agent.poll(handle) == RUNNING:
                world.agent.finish(handle)
        if starts(world, "checks") and (world.pulled or not world.in_flight(REFERENCE)):     # the core steps a waiting task each poll, never idle
            scene.handle = starts(world, "checks")[-1]
            return world
        time.sleep(0.01)
    raise AssertionError(f"the check did not start: {entries(world)[-10:]}")


@given("task 1 is in work and its check runs")
def _check_runs(scene):
    scene.tmp.mkdir(parents=True, exist_ok=True)
    scene.go = scene.tmp / "go"
    check_world(scene, f"while [ ! -e {scene.go} ]; do sleep 0.05; done; exit 137")


def kill_command(world, step, handle):
    runner = world.engine("alpha").command
    info = json.loads((runner.state / handle / "run.json").read_text())
    kill([info["pid"], *descendants(info["pid"])])
    reap(runner, handle, info["pid"])


@given("the daemon is killed and the process of the check is gone")
def _daemon_and_check_gone(scene):
    scene.update.running.stop()
    kill_command(scene.update, "checks", scene.handle)


@when("the check ends by itself with the exit code 137")
def _check_137(scene):
    scene.go.touch()
    runner = scene.update.engine("alpha").command
    wait_for(lambda: runner.poll(scene.handle) == FINISHED, "the check to end")


@when("a new daemon starts")
def _new_daemon(scene):
    world = scene.update
    if getattr(scene, "start_world", False):         # the scenarios of the start of a daemon: the poll comes after
        return start_new_daemon(scene)
    world.restart()
    steps_until_it_waits(world)


@then("the journal of task 1 records the check as lost because its process was gone")
def _check_lost(scene):
    assert [(e["lost"], e["handle"]) for e in losses(scene.update, "checks")] == [("process gone", scene.handle)]


@then("the check of task 1 is started again")
def _check_again(scene):
    assert len(starts(scene.update, "checks")) == 2


@then("the result of the check of task 1 is recorded as failed")
def _check_failed(scene):
    results = [e for e in entries(scene.update) if e.get("step") == "checks" and "result" in e]
    assert results and results[0]["result"] == "failed" and results[0]["data"]["exit"] == 137, results


@then("nothing is recorded as lost for task 1")
def _nothing_lost(scene):
    assert [e for e in entries(scene.update) if e.get("lost")] == []


# ---- the command node

@given("task 1 is at a command node and its command runs")
def _command_runs(scene):
    scene.update = world = UpdateWorld(scene.tmp, command=CommandCheck(state=scene.tmp / "checks"), engine_extra=COMMAND_NODE)
    drive(world, lambda: bool(starts(world, NODE)) and not world.daemon.busy, "the command node")
    scene.handle = starts(world, NODE)[-1]


@given("the daemon is killed and the process of the command is gone")
def _daemon_and_command_gone(scene):
    scene.update.running.stop()
    kill_command(scene.update, NODE, scene.handle)


@then("the journal of task 1 records the command node as lost because its process was gone")
def _node_lost(scene):
    assert [(e["lost"], e["handle"]) for e in losses(scene.update, NODE)] == [("process gone", scene.handle)]


@then("the command of task 1 is started again")
def _command_again(scene):
    assert len(starts(scene.update, NODE)) == 2


# ---- the owner's stop

def stop_in_world(scene):
    application.stop_task(context(scene.update), REFERENCE)


@then("the journal of task 1 ends its round as stopped by the owner")
def _ended_by_owner(scene):
    found = entries(scene.update)
    assert any(e.get("action") == "stop" and e.get("source") == "owner" for e in found), found
    assert any(e.get("ended") == "stopped by the owner" for e in found), found
