"""The core's own rules over the fake world of `tests/product/update_world.py`: a step that raises, a slot, the order."""
import pytest

from tests.product.update_world import UpdateWorld
from vataga.dispatch.application.ready import record_event
from vataga.engine.decisions import Step, Wait
from vataga.engine.journal import Journal
from vataga.engine.run import Outcome


class Broken(Exception):
    failed_step = ("worker", "")


def raises(engine, ref):
    raise Broken("boom")


@pytest.fixture
def world(tmp_path):
    made = []

    def make(**kw):
        made.append(UpdateWorld(tmp_path, repositories=("alpha",), pulled=("alpha",), **kw))
        return made[0]
    yield make
    for found in made:
        found.stop()


def quiet(world):
    for core in world.cores:
        for flight in list(core.flights.values()):
            flight.future.exception(timeout=10)


def settle_turns(world, count=4):
    for _ in range(count):
        world.advance(6)
        world.tick()
        quiet(world)
    world.tick()


def test_a_step_that_raises_is_journalled_and_tried_again_at_the_next_pass(world):
    found = world(fake=raises)
    settle_turns(found, 2)
    errors = [e for e in Journal("alpha", 1, found.state).read() if e.get("error") == "worker"]
    assert errors and errors[0]["source"] == "core"
    assert found.core.store.lease("alpha#1") is None
    assert [row.reference for row in found.core.store.ready(found.clock() + 6)] == ["alpha#1"], "ready at the next pass"


def test_a_step_that_raises_failures_times_asks_the_owner_and_is_stepped_no_more(world):
    found = world(fake=raises)
    limit = found.core.value("daemon.failures")
    settle_turns(found, limit + 4)
    entries = Journal("alpha", 1, found.state).read()
    assert sum(1 for e in entries if e.get("error") == "worker") == limit
    assert [e for e in entries if "asked" in e][-1]["asked"].endswith("gave up")
    steps = len(found.core_steps("alpha"))
    settle_turns(found, 3)
    assert len(found.core_steps("alpha")) == steps, "nothing is stepped while the question is open"


def test_a_ready_task_waits_while_the_slots_are_full_and_goes_in_the_order_of_its_class(world):
    found = world(fake=lambda engine, ref: Outcome(Wait("idle"), None, "", retry=False), queue={"parallel": 1})
    found.world.labels[1] = "backlog"
    found.block("alpha", 2)
    record_event(found.core.store, "hook", "alpha", "alpha#2", {}, found.clock())
    found.tick()
    record_event(found.core.store, "hook", "alpha", "alpha#3", {}, found.clock())
    found.tick()
    assert list(found.core.flights) == ["alpha#2"] and [row.reference for row in found.core.store.ready(found.clock())] == ["alpha#3"]
    found.release("alpha", 2)
    settle_turns(found, 2)
    assert found.core_steps("alpha") == ["alpha#2", "alpha#3"]


def test_a_task_that_a_hook_names_is_stepped_even_when_no_pass_found_it(world):
    found = world(fake=lambda engine, ref: Outcome(Step("next"), "ok", more=False))
    found.world.labels[1] = "backlog"
    record_event(found.core.store, "hook", "alpha", "alpha#5", {}, found.clock())
    found.tick()
    quiet(found)
    assert "alpha#5" in found.core_steps("alpha")
