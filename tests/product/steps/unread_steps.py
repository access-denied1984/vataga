"""Steps of the `@task-1468` scenarios of `product/task-workflow/step-failed.feature`: a task whose facts cannot be read waits for repair."""
from pytest_bdd import given, then, when

from vataga.engine import run
from vataga.engine.journal import Journal
from tests.product.steps.core_steps import quiet
from tests.product.steps.repair_steps import journal, world_of
from tests.product.update_world import RepoTracker
from tests.product.world import build


class NotFound(Exception):
    """A permanent answer of the tracker."""


@given("every read of task 1 is answered with 404")
def _every_read_fails(scene, monkeypatch):
    world = world_of(scene)
    answered, candidates = RepoTracker.task, RepoTracker.queue_candidates
    listed, scene.reads = [], []

    def task(self, number):
        if number != 1 or listed:
            return answered(self, number)
        scene.reads.append(number)
        raise NotFound("404 Not Found")

    def queue_candidates(self):     # the list of the queue still answers
        listed.append(True)
        try:
            return candidates(self)
        finally:
            listed.pop()
    monkeypatch.setattr(RepoTracker, "task", task)
    monkeypatch.setattr(RepoTracker, "queue_candidates", queue_candidates)
    assert world.engine("alpha")


@when("the core steps task 1 until it waits")
def _core_steps(scene):
    world = scene.update
    for _ in range(100):
        world.advance(world.poll_interval + 1)
        world.tick()
        quiet(world)
        if any("repair" in entry for entry in journal(world).read()):
            return


@then("the facts of task 1 were read 3 times")
def _read_three_times(scene):
    assert len(scene.reads) == 3, journal(scene.update).read()


@given("one read of task 1 failed 3 times, and a read worked after each of them")
def _failed_and_worked(scene, monkeypatch):
    _world, engine = build(scene.tmp)
    ref = run.refs.of_name(engine.loaded, engine.repository, "1")
    answered = engine.tracker.task
    for _ in range(3):
        def unanswered(number):
            raise NotFound("404 Not Found")
        monkeypatch.setattr(engine.tracker, "task", unanswered)
        run.step(engine, ref)
        monkeypatch.setattr(engine.tracker, "task", answered)
        run.step(engine, ref)
    entries = Journal(engine.repository, "1", engine.state).read()
    assert sum(entry.get("error") == "facts" for entry in entries) == 3, entries
    scene.failed = engine
