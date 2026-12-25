"""Steps of the `@task-1123` scenarios of `product/queue/update.feature`.

A new daemon starts over the state an old one left (`UpdateWorld.restart`): its journals hold started steps with no result, and its
tracker notes when its queue is read (`UpdateWorld.queue_reads`), so the order of the start is read from the world, not from the code.
"""
from pytest_bdd import given, parsers, then, when

from vataga.engine import run
from vataga.engine.agent import RUNNING
from vataga.engine.decisions import Wait
from vataga.engine.journal import Journal
from vataga.dispatch.application.ready import record_event
from tests.product.steps.update_steps import drive, last_handle, worker_runs
from tests.product.update_world import UpdateWorld

SLOW = 467          # the seconds the tracker took to answer on 16 December
GONE = 3600         # the seconds no daemon ran: what an old one read of the sources is stale by then
NAMES = {1: "alpha", 2: "beta", 3: "gamma", 4: "delta"}


def step_of_work(engine, ref):
    """The step of a task with work; a task that waits for the owner (3 and 4 here) has none: its step only waits."""
    if ref.name() in ("3", "4"):
        return run.Outcome(Wait("owner"), None, "", retry=False)
    return run.step(engine, ref)


def numbers_of(text):
    return [int(word) for word in text.replace(" and ", ",").split(",")]


def world_for(scene, numbers, fake=None):
    """The world of the scenario, with one repository for each task number (a task is its repository's one card)."""
    if getattr(scene, "update", None) is None:
        scene.update = UpdateWorld(scene.tmp, repositories=tuple(NAMES[n] for n in numbers), numbers={NAMES[n]: n for n in numbers},
                                   queue={"parallel": 4}, fake=fake, code=False)
    return scene.update


def finish_workers(scene, numbers):
    """The workers of the tasks run, then end while the daemon is gone: nothing records their results."""
    scene.start_world = True
    world = world_for(scene, numbers)
    for number in numbers:
        drive(world, lambda number=number: worker_runs(world, NAMES[number], number) and not world.in_flight(f"{NAMES[number]}#{number}"),
              f"the worker of task {number} to run with its step harvested")
    for number in numbers:
        world.agent.finish(world.worker(NAMES[number], number))
    world.kill_core()
    scene.starts_before = len(world.agent.starts)


# Rule: After a start the results of finished runs are recorded first, before the queue is read


@given("the worker of task 1 finished while the daemon was gone")
def _worker_finished_while_gone(scene):
    finish_workers(scene, [1])


@given(parsers.parse("the workers of tasks {tasks} finished while the daemon was gone"))
def _workers_finished_while_gone(scene, tasks):
    finish_workers(scene, numbers_of(tasks))


@given(parsers.parse("only {count} steps may run at a time"))
@given(parsers.parse("only {count} step may run at a time"))
def _parallel(scene, count):
    scene.parallel = {"one": 1, "two": 2}[count]
    if getattr(scene, "update", None) is not None:      # a world that runs already
        scene.update.set_queue(parallel=scene.parallel)
        scene.update.daemon.reload(force=True)


@given("the tracker answers the queue slowly")
def _slow_tracker(scene):
    scene.update.queue_slow = SLOW


def start_new_daemon(scene):
    """`a new daemon starts` of the scenarios of the start (`lost_steps` has the step, for the others): it ticks nothing, the first poll is the test's."""
    world = scene.update
    if getattr(scene, "parallel", None):
        world.set_queue(parallel=scene.parallel)
    world.queue_reads.clear()
    world.advance(GONE)
    world.restart()


def first_read(scene):
    """The world as it was at the first read of a queue after the new daemon started. A turn of the core waits for no step and no pass,
    so turns are taken, each with what it put on the pool ended, until the queue is read."""
    world = scene.update
    for _ in range(20):
        world.tick()
        world.settle()
        if world.queue_reads:
            break
    assert world.queue_reads, "the queue was not read"
    return world.queue_reads[0]


@then(parsers.parse("the result of the worker of task {number:d} is recorded before the queue of the tracker is read"))
def _recorded_before_the_read(scene, number):
    assert ("worker", "done") in first_read(scene)["recorded"][NAMES[number]]


@then(parsers.parse("the results of the workers of tasks {tasks} are recorded before the queue of the tracker is read"))
def _all_recorded_before_the_read(scene, tasks):
    read = first_read(scene)
    assert [n for n in numbers_of(tasks) if ("worker", "done") not in read["recorded"][NAMES[n]]] == []


@then("no new run was started before the queue was read")
def _no_run_before_the_read(scene):
    assert scene.update.queue_reads[0]["starts"] == scene.starts_before


# Rule: the order of a pass


@given("tasks 3 and 4 wait for the owner and the worker of task 1 has finished")
def _owner_tasks_and_a_finished_worker(scene):
    world = world_for(scene, [1, 3, 4], fake=step_of_work)
    for number in (3, 4):                   # begun, and asking: their journal ends in an open question
        Journal(NAMES[number], str(number), world.state).append(
            {"asked": "which way?", "options": {"left": "left"}, "head": None, "reason": "the owner decides", "source": "engine"})
    drive(world, lambda: worker_runs(world, "alpha", 1) and not world.in_flight("alpha#1") and not world.in_flight("gamma#3")
          and not world.in_flight("delta#4"), "the worker of task 1 to run and the tasks of the owner to rest")
    world.agent.finish(world.worker("alpha", 1))
    scene.steps_before = len(world.steps)


def dispatch_in_world(scene):
    """`the daemon dispatches` of a scenario over the update world (`branch_steps` has the step, for the others)."""
    world = scene.update
    world.advance(world.core.value("core.watch_interval") + 1)     # the core looks at the runs again: the worker's end is found
    for number, name in NAMES.items():      # a sweep makes every begun task ready, the answers of the owner their own tasks
        if name in world.repositories:
            record_event(world.core.store, "answered" if number in (3, 4) else "settings", name, f"{name}#{number}", {}, world.clock())
    def stepped():
        reviewer = last_handle(world, "alpha", 1, "reviewer")
        if reviewer is not None and world.agent.poll(reviewer) == RUNNING:
            world.agent.finish(reviewer)            # the review of task 1 ends, so its slot frees for the others
        elif reviewer is None or world.agent.poll(reviewer) != RUNNING:
            world.advance(1)        # a run that ended before the core watched it is found at the next look, `core.watch_interval` on
        return {3, 4} <= {int(ref.rpartition("#")[2]) for _, _, ref in world.steps[scene.steps_before:]}
    drive(world, stepped, "every task to be stepped")


@then("the first step is a step of task 1")
def _first_step(scene):
    refs = [ref for _, _, ref in scene.update.steps[scene.steps_before:]]
    assert refs[0] == "alpha#1", refs


@then("the steps of tasks 3 and 4 come last")
def _owner_steps_last(scene):
    refs = [ref for _, _, ref in scene.update.steps[scene.steps_before:]]
    assert sorted(refs[-2:]) == ["delta#4", "gamma#3"], refs
