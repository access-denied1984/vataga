"""The end of a run is an event the core sees (`docs/adr/0015-work-is-pulled-under-a-lease.md` decision 7): the `exit` file of a run of a held
task, a leader that exited, and the run check of a leader that is gone with no `exit`. The clock is the world's: the tests move it."""
import json
import os
import subprocess

import pytest

from tests.product.update_world import UpdateWorld
from vataga.dispatch.application.ready import record_event
from vataga.engine import processes
from vataga.engine.adapters.command_check import CommandCheck
from vataga.engine.decisions import Wait
from vataga.engine.journal import Journal
from vataga.engine.run import Outcome

HANDLE = "check-1"


@pytest.fixture
def held(tmp_path):
    """A core that holds task 1 of alpha: its journal says a command run `HANDLE` began, its step (which does nothing) was harvested."""
    made = []

    def make():
        world = UpdateWorld(tmp_path, repositories=("alpha",), pulled=("alpha",), command=CommandCheck(state=tmp_path / "checks"),
                            fake=lambda engine, ref: Outcome(Wait("idle"), None, "", retry=False))
        made.append(world)
        world.world.labels[1] = "backlog"           # no pass finds it: the hook below does
        journal = Journal("alpha", 1, world.state)
        journal.append({"workflow": "task", "source": "engine"})
        journal.append({"started": "checks", "handle": HANDLE, "runs": "command"})
        record_event(world.core.store, "hook", "alpha", "alpha#1", {}, world.clock())
        world.tick()
        world.core.flights["alpha#1"].future.exception(timeout=10)
        world.tick()
        assert not world.core.flights, "the step was harvested"
        home = tmp_path / "checks" / HANDLE
        home.mkdir(parents=True)
        return world, home
    yield make
    for world in made:
        world.stop()


def ended_events(world):
    return [event for event in world.core.store.events("alpha#1", "run ended")]


def look(world, seconds):
    world.advance(seconds)
    world.tick()


def test_the_exit_file_of_a_run_of_a_held_task_is_the_end_of_the_run(held):
    world, home = held()
    look(world, 1)
    assert ended_events(world) == [], "the run goes on"
    (home / "exit").write_text("0")
    look(world, world.core.value("core.watch_interval"))
    assert len(ended_events(world)) == 1
    look(world, 1)
    world.core.flights and world.core.flights["alpha#1"].future.exception(timeout=10)
    assert len(ended_events(world)) == 1, "once per run"


def test_a_leader_that_exited_is_the_end_of_its_run_whoever_started_it(held):
    world, home = held()
    leader = subprocess.Popen(["true"])
    processes.lead(HANDLE, leader)
    os.waitid(os.P_PID, leader.pid, os.WEXITED | os.WNOWAIT)
    look(world, world.core.value("core.watch_interval"))
    assert len(ended_events(world)) == 1
    assert leader.returncode == 0 and HANDLE not in processes.LEADERS, "the core reaped it"


def record_leader(home, process_id, started):
    (home / "run.json").write_text(json.dumps({"format": processes.FORMAT, "pid": process_id, "started": started, "run_token": "t"}))


def test_a_leader_gone_with_no_exit_is_found_by_the_run_check_not_before(held):
    world, home = held()
    gone = subprocess.Popen(["true"])
    gone.wait()
    record_leader(home, gone.pid, 1)
    look(world, world.core.value("core.run_check_interval") - 1)
    assert ended_events(world) == []
    look(world, 1)
    assert len(ended_events(world)) == 1


def test_a_leader_that_lives_is_not_the_end_of_its_run(held):
    world, home = held()
    record_leader(home, os.getpid(), processes.process_start(os.getpid()))
    look(world, world.core.value("core.run_check_interval"))
    look(world, world.core.value("core.run_check_interval"))
    assert ended_events(world) == []


def test_a_run_that_wrote_its_exit_is_no_run_of_the_check(held):
    """The `exit` file is the end, seen at the first look; the run check does not count it a second time."""
    world, home = held()
    gone = subprocess.Popen(["true"])
    gone.wait()
    record_leader(home, gone.pid, 1)
    (home / "exit").write_text("0")
    look(world, world.core.value("core.run_check_interval"))
    world.core.flights and world.core.flights["alpha#1"].future.exception(timeout=10)
    assert len(ended_events(world)) == 1


def test_a_run_that_ends_while_its_task_is_stepped_is_an_event_once_the_step_is_harvested(held):
    """The event lets go of the task's lease, so it is not made while a step holds the task."""
    world, home = held()
    world.block("alpha", 1)
    record_event(world.core.store, "hook", "alpha", "alpha#1", {}, world.clock())
    world.tick()
    assert "alpha#1" in world.core.flights
    (home / "exit").write_text("0")
    look(world, world.core.value("core.watch_interval"))
    assert ended_events(world) == [] and world.core.store.lease("alpha#1") is not None
    world.release("alpha", 1)
    world.core.flights["alpha#1"].future.exception(timeout=10)
    world.tick()
    look(world, world.core.value("core.watch_interval"))
    assert len(ended_events(world)) == 1
