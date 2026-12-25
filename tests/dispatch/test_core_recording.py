"""At a start the core records the finished runs before it reads the queue (`Core.find_unrecorded`)."""
import pytest

from tests.product.steps.update_steps import drive, recorded, worker_runs
from tests.product.update_world import UpdateWorld


@pytest.fixture
def world(tmp_path):
    """A world whose worker of task 1 finished while no core ran."""
    found = UpdateWorld(tmp_path, repositories=("alpha",), pulled=("alpha",), code=False)
    drive(found, lambda: worker_runs(found, "alpha", 1) and not found.in_flight("alpha#1"), "the worker of task 1 to run")
    found.agent.finish(found.worker("alpha", 1))
    found.kill_core()
    found.queue_reads.clear()
    found.advance(3600)     # no core ran this long: what it read of the sources is stale
    yield found
    found.stop()


def turns(world, count=20):
    """Turns at one moment, each with what it put on the pool ended, until the queue is read or `count` were taken."""
    for _ in range(count):
        world.tick()
        world.settle()
        if world.queue_reads:
            break


def test_a_recording_step_that_does_not_end_holds_the_queue_no_longer_than_start_record_wait(world):
    world.block("alpha", 1)
    world.restart()
    turns(world, 4)
    assert "alpha#1" in world.busy() and world.queue_reads == []
    world.advance(world.core.value("daemon.start_record_wait"))
    turns(world)
    assert world.queue_reads


def test_a_finished_run_of_a_task_with_no_lease_is_recorded_before_the_queue_is_read(world):
    world.core = None
    world.start_core()
    with world.core.store.transaction() as tx:      # as a store that lost the lease: nothing but the journal says the run is unrecorded
        tx.drop_lease("alpha#1")
        tx.drop_ready("alpha#1")
    world.core.find_unrecorded(world.clock())
    turns(world)
    assert world.queue_reads and ("worker", "done") in world.queue_reads[0]["recorded"]["alpha"]
    assert recorded(world, "alpha", 1)
