"""Steps of the `@task-1427` examples of `product/inbox/digest.feature`: the tasks that wait for repair for one cause are one problem.

A real `Daemon` over the threaded fake world, one task in each of 3 repositories."""
from datetime import datetime, timezone

from pytest_bdd import given, then, when

from vataga.engine import inbox
from tests.product.steps import repair_steps
from tests.product.steps.digest_steps import Phone
from tests.product.steps.problem_steps import TELEGRAM, pass_time, rows, turns_until
from tests.product.update_world import UpdateWorld

TASKS = {"alpha": 1, "beta": 2, "gamma": 3}
CAUSE = "waits for repair"


def journal_of(world, name):
    return world.daemon.journal(world.engine(name), world.ref(name, TASKS[name])).read()


def tries(world):
    return {name: sum(1 for entry in journal_of(world, name) if entry.get("error") == "push") for name in TASKS}


@given('3 tasks wait for repair because the step "push" raised the same error')
def _three_wait(scene, monkeypatch):
    world = scene.update = UpdateWorld(scene.tmp, repositories=tuple(TASKS), numbers=TASKS, engine_extra=TELEGRAM, code=False,
                                       start=datetime.now(timezone.utc))
    for engine in world.engines.values():
        engine.now = world.clock.now
    scene.phone = world.daemon.notifier = Phone()
    repair_steps.broken(scene, monkeypatch, "push")
    scene.hour = lambda: pass_time(scene, 3600)       # what "an hour passes" does
    turns_until(world, lambda: all(any("repair" in entry for entry in journal_of(world, name)) for name in TASKS))


@given("the owner was told of it")
def _told(scene):
    pass_time(scene, 3600)
    assert ["3 tasks wait" in message for message in scene.phone.messages] == [True], scene.phone.messages


@when("each of them was tried again and failed")
def _tried_again(scene):
    before = tries(scene.update)
    scene.update.advance(3601)
    turns_until(scene.update, lambda: all(count > before[name] for name, count in tries(scene.update).items()))
    pass_time(scene, 3600)


@then("the queue shows 1 row for that error, and it says that 3 tasks wait")
def _one_row(scene):
    [row] = rows(scene)
    assert (row["kind"], row["name"], row["reason"].partition(":")[0]) == ("engine", CAUSE, "RuntimeError"), row
    assert sorted(row["waiting"]) == [f"{name}#{number}" for name, number in TASKS.items()], row


@then("the inbox holds 1 notice of that error")
def _one_notice(scene):
    world = scene.update
    notices = [item for item in inbox.listing(world.state, world.daemon.engines().get) if item.id == "0"]
    assert [(item.title, "3 tasks wait" in item.step, "RuntimeError" in item.output) for item in notices] == [(CAUSE, True, True)], notices
