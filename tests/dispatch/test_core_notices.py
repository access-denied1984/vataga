"""The core keeps the notices of what holds its tasks back: a held provider and a long wait for the tracker."""
from datetime import datetime

import pytest

from tests.product.update_world import UpdateWorld
from vataga.engine import holds, inbox
from vataga.engine.decisions import Wait
from vataga.engine.journal import Journal
from vataga.engine.run import Outcome


@pytest.fixture
def world(tmp_path):
    found = UpdateWorld(tmp_path, repositories=("alpha",), pulled=("alpha",), fake=lambda engine, ref: Outcome(Wait("none"), None, "", retry=False))
    yield found
    found.stop()


def journal(world, name=1):
    return Journal("alpha", name, world.state)


def turn(world):
    world.advance(world.poll_interval + 1)
    world.tick()
    world.settle()
    world.tick()


def asked(world):
    return [ask["asked"] for ask in inbox.open_asks(journal(world, 0).read())]


def test_a_long_wait_for_the_tracker_is_one_notice_that_closes_with_the_wait(world):
    began = datetime.fromisoformat(journal(world).append(
        {"waiting": "rules", "waiting_for": "tracker_read", "reason": "unread", "source": "engine"})["at"]).timestamp()
    turn(world)
    assert asked(world) == []
    world.advance(began + world.core.engine("alpha").loaded.repository_value("alpha", "rules.wait_notice_after") - world.clock())
    turn(world)
    turn(world)
    assert asked(world) == ["alpha#1 waits for the tracker"]
    journal(world).append({"step": "rules", "result": "ok", "source": "engine"})
    turn(world)
    assert asked(world) == []


def test_a_held_provider_a_task_waits_for_is_one_problem(world):
    engine = world.core.engine("alpha")
    holds.hold(world.state, engine.loaded, "nous:solar", {"kind": "auth", "scope": "provider"}, "handle", engine.now())
    journal(world).append({"waiting": "worker", "waiting_for": "pool", "held_models": ["nous:solar"], "reason": "held", "source": "engine"})
    turn(world)
    assert [item.title for item in inbox.problem_items(world.state, "inbox")] == ["nous"]


def test_a_notice_of_a_hold_an_earlier_engine_left_open_is_closed_by_the_core(world):
    journal(world, 0).append({"asked": "nous is held", "token": "hold:nous", "options": {}, "head": None, "source": "daemon"})
    turn(world)
    assert asked(world) == []
