"""The core's passes of a repository one of whose sources is busy (ADR 0016 decisions 3 and 7), through `run_passes`."""
from concurrent.futures import wait

import pytest

from tests.product.patience import WAIT
from tests.product.update_world import UpdateWorld
from vataga.intake.domain.cache import Key

INTERVAL, BUSY = 900, 60


def alpha(tmp_path, extra=""):
    """A pulled alpha whose tracker and code host are two accounts; a pass lists the pull requests of the code host too."""
    found = UpdateWorld(tmp_path, repositories=("alpha",), pulled=("alpha",), poll_interval=INTERVAL,
                        repository_extra='code_host = "github"\n' + extra, tap=True, code=False)
    found.engines["alpha"].host.lists = lambda: [("open_prs", ())]
    return found


@pytest.fixture
def world(tmp_path):
    found = alpha(tmp_path)
    yield found
    found.stop()


@pytest.fixture
def queue_only(tmp_path):
    """As `world`, its workflows starting from the tracker queue alone: the discovery does not need the code host, though a pass lists it."""
    found = alpha(tmp_path, 'enabled_workflows = ["task"]\n')
    found.engines["alpha"].host.lists = lambda: [("open_prs", ())]
    yield found
    found.stop()


def passes(world):
    """A turn of the passes: the one that is due starts, ends and is harvested."""
    world.core.run_passes(world.clock())
    wait(list(world.core.passing.values()), timeout=WAIT)
    world.core.run_passes(world.clock())


def refuse_the_tracker(world):
    core = world.core
    core.intake.account(core.engine("alpha"), "tracker").refused(world.clock() + BUSY)


def host_reads(world):
    return world.calls.count(("core", "alpha", "open_prs"))


def test_the_pass_after_one_a_busy_source_ended_comes_when_the_source_may_be_asked(world):
    refuse_the_tracker(world)
    until = world.clock() + BUSY
    passes(world)
    assert world.core.next_pass["alpha"] == until


def test_a_marked_list_brings_no_pass_before_a_busy_source_may_be_asked(world):
    passes(world)
    refuse_the_tracker(world)
    world.core.intake.store.mark_stale([Key("tracker", "queue", ())])
    world.advance(1)
    passes(world)       # the mark brings it forward: the busy tracker ends it
    read = host_reads(world)
    for _ in range(3):
        world.advance(1)
        passes(world)
    assert host_reads(world) == read and not world.core.passing
    world.advance(BUSY)
    passes(world)
    assert host_reads(world) == read + 1


def refuse_the_host(world):
    core = world.core
    core.intake.account(core.engine("alpha"), "host").refused(world.clock() + BUSY)


def queue_reads(world):
    return world.calls.count(("core", "alpha", "queue"))


def test_a_busy_source_the_discovery_does_not_need_holds_no_pass(queue_only):
    refuse_the_host(queue_only)
    due = queue_only.clock() + INTERVAL
    passes(queue_only)
    assert queue_only.core.next_pass["alpha"] == due


def test_a_marked_list_of_the_other_source_brings_the_pass_while_one_is_busy(queue_only):
    passes(queue_only)
    refuse_the_host(queue_only)
    queue_only.core.intake.store.mark_stale([Key("tracker", "queue", ())])
    read = queue_reads(queue_only)
    queue_only.advance(1)
    passes(queue_only)
    assert queue_reads(queue_only) > read


def test_a_marked_list_of_the_busy_source_brings_no_pass(queue_only):
    passes(queue_only)
    refuse_the_host(queue_only)
    queue_only.core.intake.store.mark_stale([Key("host", "open_prs", ())])
    read = queue_reads(queue_only)
    for _ in range(3):
        queue_only.advance(1)
        passes(queue_only)
    assert queue_reads(queue_only) == read
