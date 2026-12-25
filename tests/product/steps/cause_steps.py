"""Steps of the `@task-1427` examples of `product/inbox/digest.feature`: the tasks that wait for repair for one cause are one problem.

A real `Daemon` over the threaded fake world, one task in each of 3 repositories."""
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from pytest_bdd import given, parsers, then, when

from vataga.engine import findings, inbox
from vataga.engine.journal import Journal
from vataga.findings.application import repair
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


# ---- the engine enters a finding for its own failure

ENGINE = "acme/engine"
WORKFLOWS = '[repository_defaults]\nenabled_workflows = ["task", "finding"]\n'


def repair_world(scene, repository=ENGINE):
    """Two repositories with a task each, and `acme/engine`, whose card is not in the queue: what a failure of the engine is entered in."""
    if getattr(scene, "update", None) is None:
        numbers = {"alpha": 1, "beta": 2, ENGINE: 9}
        world = scene.update = UpdateWorld(scene.tmp, repositories=tuple(numbers), numbers=numbers, code=False, start=datetime.now(timezone.utc),
                                           engine_extra=WORKFLOWS + f'[repairs]\nrepository = "{repository}"\n')
        world.world.labels[9] = "later"
        for engine in world.engines.values():
            engine.now = world.clock.now
    return scene.update


def task_entries(world, name):
    return world.daemon.journal(world.engine(name), world.ref(name, {"alpha": 1, "beta": 2}[name])).read()


def findings_of(world, repository=None):
    """`{(repository, journal): record}` of the findings the journals hold."""
    found = {}
    for name_of, name in Journal.all(world.state):
        if repository not in (None, name_of):
            continue
        for entry in Journal(name_of, name, world.state).read():
            if "finding" in entry:
                found[name_of, name] = entry["finding"]
    return found


def wait_for_repair(scene, *names):
    world = scene.update
    turns_until(world, lambda: all(any("repair" in entry for entry in task_entries(world, name)) for name in names))
    pass_time(scene, 1)


def raising(error):
    """A call that raises a new `error()` each time, as a real one does: one instance raised again keeps the frames of every raise before."""
    def failing(*args, **kwargs):
        raise error()
    return failing


@given(parsers.parse('failures of the engine are entered in the repository "{repository}"'))
def _entered_in(scene, repository):
    repair_world(scene, repository)


@given("the settings name no repository for repairs")
def _no_repository(scene):
    repair_world(scene, "")


@given('2 tasks wait for repair because the step "push" raised the same error in the engine\'s code')
def _two_wait(scene, monkeypatch):
    world = scene.update
    for name in ("alpha", "beta"):
        monkeypatch.setattr(world.engine(name).git, "push", raising(lambda: RuntimeError("boom")))
    wait_for_repair(scene, "alpha", "beta")


@given('task 1 waits for repair because git failed in "push", and task 2 because git failed in "merge base"')
def _git_failed(scene, monkeypatch):
    world = scene.update
    failed = lambda: subprocess.CalledProcessError(128, ["git"])
    monkeypatch.setattr(world.engine("alpha").git, "push", raising(failed))
    monkeypatch.setattr(world.engine("beta").git, "merge_base", raising(failed))
    wait_for_repair(scene, "alpha", "beta")
    assert [next(e["repair"] for e in task_entries(world, name) if "repair" in e) for name in ("alpha", "beta")] == ["push", "merge base"]


@given('a task waits for repair because the step "push" raised in the engine\'s code')
def _one_waits(scene, monkeypatch):
    world = scene.update
    monkeypatch.setattr(world.engine("alpha").git, "push", raising(lambda: RuntimeError("boom")))
    wait_for_repair(scene, "alpha")


@given("a finding waits for repair because its step raised in the engine's code")
def _a_finding_waits(scene, monkeypatch):
    world = scene.update
    for number in (1, 2):
        world.world.labels[number] = "later"
    start = world.agent.start

    def refusing(spec, *args, **kwargs):
        if spec.role == "chat":
            return start(spec, *args, **kwargs)
        raise RuntimeError("boom")
    monkeypatch.setattr(world.agent, "start", refusing)
    ref, _ = findings.enter(world.engine("alpha"), findings.make("a.py:1", "odd", "wrong"))
    scene.before = set(findings_of(world))
    turns_until(world, lambda: any("repair" in entry for entry in Journal("alpha", ref.name(), world.state).read()))
    pass_time(scene, 1)


@then(parsers.parse('"{repository}" has 1 finding, at the line of the engine that raised'))
def _one_finding(scene, repository):
    [record] = findings_of(scene.update, repository).values()
    path, line = record["location"].rsplit(":", 1)
    assert path.startswith("vataga/engine/"), record
    assert ".push(" in (Path(__file__).resolve().parents[3] / path).read_text().splitlines()[int(line) - 1], record


@then(parsers.parse('"{repository}" has {count:d} findings'))
def _count_findings(scene, repository, count):
    assert len(findings_of(scene.update, repository)) == count, findings_of(scene.update)


@then("no repository has a new finding")
def _none_anywhere(scene):
    assert findings_of(scene.update) == {}


@then(parsers.parse('"{repository}" has no new finding'))
def _no_new(scene, repository):
    assert findings_of(scene.update, repository) == {}
    assert set(findings_of(scene.update)) == scene.before


# ---- the tasks of a repair join the queue

OWNERS = ["beta#2", "alpha#1"]      # the owner's order, as he wrote it
FILED = f"{ENGINE}#10"              # the task the finding of the failure files


@given(parsers.parse('the queue takes tasks in the owner\'s order and repairs stand "{place}"'))
def _ordered_queue(scene, place):
    numbers = {"alpha": 1, "beta": 2, ENGINE: 9}
    world = scene.update = UpdateWorld(
        scene.tmp, repositories=tuple(numbers), numbers=numbers, code=False, start=datetime.now(timezone.utc),
        queue={"take": '"order"', "order": json.dumps(OWNERS)},
        engine_extra=WORKFLOWS + f'[repairs]\nrepository = "{ENGINE}"\nqueue = "{place}"\n')
    for engine in world.engines.values():
        engine.now = world.clock.now
    turns_until(world, lambda: set(OWNERS) <= set(order_of(world)))


@when("the finding of a failure of the engine files a task")
def _files_a_task(scene):
    world = scene.update
    engine = world.engine(ENGINE)
    ref, _ = findings.enter(engine, findings.make("vataga/engine/run.py:1", *repair.finding_of("push")), repair="push")
    Journal(ENGINE, ref.name(), world.state).append({"step": "add tasks", "result": "ok", "data": {"tasks": [10]}, "source": "engine"})
    reads = len(world.queue_reads)

    def read_again():
        world.advance(world.poll_interval + 1)
        return len(world.queue_reads) >= reads + 2 * len(world.engines)
    turns_until(world, read_again)


def order_of(world):
    """The tasks not ended, in the order the core takes them in."""
    return sorted((reference for reference, *_, ended in world.core.store.refs() if not ended), key=world.core.sort_key)


def queued_tasks(world):
    return [reference for reference in order_of(world) if reference in (*OWNERS, FILED)]


@then("that task is the first of the queue")
def _first(scene):
    assert queued_tasks(scene.update) == [FILED, *OWNERS]


@then("that task is the last of the queue")
def _last(scene):
    assert queued_tasks(scene.update) == [*OWNERS, FILED]


@then("that task is not in the queue")
def _not_queued(scene):
    assert queued_tasks(scene.update) == OWNERS


@then("the owner's order in the settings is as he wrote it")
def _unwritten(scene):
    world = scene.update
    assert f"order = {json.dumps(OWNERS)}\n" in (world.tmp / "engine.toml").read_text()
    assert list(world.daemon.value("queue.order")) == OWNERS
