"""Steps of the `@task-1423` scenarios of `product/task-workflow/step-failed.feature`: a task whose step keeps failing waits for repair.

A real `Daemon` over the threaded fake world. The engine's clock is the world's, which begins at the real time so that the age of a
failure (measured from the `at` of its journal entry) is the time the test lets pass.
"""
from dataclasses import replace
from datetime import datetime, timezone

from pytest_bdd import given, parsers, then, when

from vataga.engine import application, daemon, epics, inbox, pin, run
from vataga.engine.agent import RUNNING
from vataga.engine.journal import Journal
from tests.product.steps import target_taken_in_steps as conflict_steps
from tests.product.steps.workflow_steps import journal as journal_of_task, step_until_it_waits
from tests.product.update_world import UpdateWorld
from tests.product.world import REPOSITORY as EPIC_REPOSITORY

NUMBERS = {"alpha": 1, "beta": 2}
REPOSITORY = {number: name for name, number in NUMBERS.items()}


def world_of(scene, repositories=("alpha",), **options):
    if getattr(scene, "update", None) is None:
        scene.update = UpdateWorld(scene.tmp, repositories=repositories, start=datetime.now(timezone.utc), **options)
        for engine in scene.update.engines.values():
            engine.now = scene.update.clock.now
    return scene.update


def journal(world, number=1):
    name = REPOSITORY[number]
    return world.daemon.journal(world.engine(name), world.ref(name, number))


def until_it_waits(world, number=1, done=lambda: False):
    """Turns of the daemon, each past the poll interval, every run ended, until the journal stops growing (or `done()`)."""
    # Daemon acceptance: bounded condition waits, not sleeps; test_what_holds_a_task tests the hold rule.
    quiet, size = 0, -1
    for _ in range(200):
        world.advance(world.poll_interval + 1)
        world.tick()
        world.wait_until(lambda: all(future.done() for future in list(world.daemon.busy.values())), what="the steps to end")
        world.tick()
        if done():
            return
        for handle, state in list(world.agent.state.items()):
            if state == RUNNING:
                world.agent.finish(handle)
        entries = journal(world, number).read()
        quiet = quiet + 1 if len(entries) == size and not world.daemon.busy else 0
        size = len(entries)
        if quiet >= 4:
            return
    raise AssertionError(f"the task did not settle: {journal(world, number).read()[-10:]}")


def failed_runs(world, step, number=1):
    return sum(1 for e in journal(world, number).read()
               if step in (e.get("error"), e.get("aborted")) or (e.get("step") == step and e.get("result") == "failed"))


def passed(world, step):
    return any(e.get("step") == step and e.get("result") == "ok" for e in journal(world).read())


def broken(scene, monkeypatch, step, fails="raises"):
    """`step` fails in every run until `scene.works` is set."""
    world = scene.update
    action = run.ACTIONS[step]
    scene.works = False

    def failing(ctx, name):
        if scene.works:
            return action.run(ctx, name)
        if fails == "raises":
            raise RuntimeError("boom")
        return run.Aborted("refused by the code host") if fails == "is refused" else run.Done("failed")
    monkeypatch.setitem(run.ACTIONS, step, replace(action, run=failing))


def seed(world, *entries):
    """The journal of task 1 as a round that got this far left it."""
    for entry in entries:
        journal(world).append({"source": "engine", **entry})


# ---- a step that fails in every run

@given(parsers.re(r'the step "(?P<step>[^"]+)" of task 1 (?P<fails>raises|is refused|fails) in every run'))
def _fails_in_every_run(scene, monkeypatch, step, fails):
    world = world_of(scene, repository_extra='setup = "true"\n' if step == "setup" else "")
    broken(scene, monkeypatch, step, fails)
    if step == "stands down":       # the walk has passed: the stand is given back next
        seed(world, {"step": "branch", "result": "ok"}, {"step": "qa", "result": "pass"})
    elif step == "cleanup":         # the task was closed: the round ends and is cleaned up
        world.world.states[1] = "closed"
        seed(world, {"step": "branch", "result": "ok"})


@then(parsers.re(r'the step "(?P<step>[^"]+)" of task 1 was run (?P<count>\d+) times'))
def _was_run(scene, step, count):
    assert failed_runs(scene.update, step) == int(count), journal(scene.update).read()


def waits_for_repair(world):
    name = "alpha"
    engine, ref = world.engine(name), world.ref(name, 1)
    assert daemon.step_of(engine, ref, journal(world).read()) == "waits: wait for repair", journal(world).read()


@then("task 1 waits for repair")
def _waits(scene):
    waits_for_repair(scene.update)


# ---- a repository that wants to be asked

ASK = "step failed"
ASKS = f"""
[workflows.task.interrupts."step fails"]
to = "{ASK}"
[workflows.task.nodes."wait for repair"]
disabled = true
[workflows.task.nodes."{ASK}"]
kind = "ask"
options = ["retry", "stop"]
recommended = "retry"
[workflows.task.edges."{ASK}: stop"]
from = "{ASK}"
to = "stop"
"""
TO_THE_ORCHESTRATOR = f"""
[workflows.task.edges."{ASK}: orchestrator"]
from = "{ASK}"
to = "orchestrator"
when = "role_answers('{ASK}') && visits('{ASK}') < 2"
"""


@given('the settings lead the interrupt "step fails" of the workflow task to an ask')
def _asks(scene):
    world_of(scene, engine_extra=ASKS)


@given('the settings lead the interrupt "step fails" of the workflow task to an ask that the orchestrator answers')
def _asks_the_orchestrator(scene):
    world_of(scene, engine_extra=ASKS + TO_THE_ORCHESTRATOR, repository_extra='questions = {answered_by = "orchestrator"}\n')


def orchestrator_starts(world):
    return [handle for role, number, handle in world.agent.starts if role == "orchestrator" and number == 1]


@given("the orchestrator cannot be started")
def _cannot_start(scene, monkeypatch):
    agent = scene.update.agent
    start, scene.refused_starts = agent.start, []

    def refusing(spec, handle=None, **options):
        if spec.role != "orchestrator":
            return start(spec, handle=handle, **options)
        scene.refused_starts.append(handle)
        raise RuntimeError("no orchestrator")
    monkeypatch.setattr(agent, "start", refusing)


@given(parsers.parse('the step "{step}" of task 1 raised 3 times and works again'))
def _raised_and_works(scene, monkeypatch, step):
    world = scene.update
    broken(scene, monkeypatch, step)
    until_it_waits(world, done=lambda: bool(orchestrator_starts(world)))
    assert failed_runs(world, step) == 3 and orchestrator_starts(world), journal(world).read()
    scene.works = True


def orchestrator_answers(scene, option):
    """The run of the orchestrator that is going ends with `option`."""
    world = scene.update
    [handle] = orchestrator_starts(world)
    world.agent.results[handle] = {"verdict": "answer", "data": {"option": option, "text": "try it again"}, "session": "s"}
    world.agent.finish(handle)
    until_it_waits(world, done=lambda: passed(world, "push"))


@then("the inbox holds that ask of task 1 once")
def _holds_the_ask(scene):
    entries = journal(scene.update).read()
    assert [e["asked"] for e in inbox.open_asks(entries)] == [ASK], entries
    assert not [e for e in entries if "repair" in e], entries
    if hasattr(scene, "refused_starts"):
        assert len(scene.refused_starts) == 1, entries


# ---- a slot

@given("one task may run at a time")
def _one_at_a_time(scene):
    world = world_of(scene, ("alpha", "beta"), queue={"parallel": 1})
    world.world.labels[2] = "later"      # not in the queue until task 1 waits


@given("task 1 waits for repair")
def _already_waits(scene, monkeypatch):
    broken(scene, monkeypatch, "push")
    until_it_waits(scene.update)
    waits_for_repair(scene.update)


@when("the daemon steps task 2 until it waits")
def _steps_task_two(scene):
    scene.update.world.labels[2] = "queue"
    until_it_waits(scene.update, 2)


# ---- a round of an older scheme

@given('the round of task 1 began under a scheme without the interrupt "step fails"')
def _older_scheme(scene):
    world = world_of(scene)
    scheme = world.engine("alpha").loaded.scheme("alpha", "task")
    older = replace(scheme, nodes={id: node for id, node in scheme.nodes.items() if id != "wait for repair"},
                    edges=tuple(edge for edge in scheme.edges if edge.from_ != "wait for repair"),
                    interrupts=tuple(one for one in scheme.interrupts if one.id != "step fails"))
    assert older != scheme, "the shipped scheme has no interrupt to leave out"
    seed(world, {"scheme": pin.pin_record(older)})


@then('the inbox holds the question "push: gave up" of task 1')
def _gave_up(scene):
    assert [e["asked"] for e in journal(scene.update).read() if "asked" in e] == ["push: gave up"]


# ---- a run that is lost

def worker_starts(world):
    return [handle for role, number, handle in world.agent.starts if role == "worker" and number == 1]


@given(parsers.parse("task 1 waits for repair after its worker was lost {count:d} times"))
def _waits_after_losses(scene, monkeypatch, count):
    world = world_of(scene)
    # Daemon acceptance uses bounded condition waits; test_what_holds_a_task tests the hold rule directly.
    lost = set()
    monkeypatch.setattr(world.agent, "lost", lambda handle: "process gone" if handle in lost else None)
    for _ in range(200):
        world.advance(world.poll_interval + 1)
        world.tick()
        world.wait_until(lambda: all(future.done() for future in list(world.daemon.busy.values())), what="the steps to end")
        for handle in worker_starts(world):
            if world.agent.poll(handle) == RUNNING and len(lost) < count:
                lost.add(handle)
                world.agent.finish(handle)
        if len(lost) == count and any(e.get("aborted") == "worker" and e.get("handle") == worker_starts(world)[-1]
                                      for e in journal(world).read()):
            break
    until_it_waits(world)
    assert sum(1 for e in journal(world).read() if e.get("aborted") == "worker" and e.get("lost")) == count, journal(world).read()
    assert len(worker_starts(world)) == count, journal(world).read()
    waits_for_repair(world)
    scene.started_before = count


@then(parsers.re(r"the worker of task 1 is started (?P<count>\d+) times?"))
def _worker_started(scene, count):
    assert len(worker_starts(scene.update)) - scene.started_before == int(count), journal(scene.update).read()


# ---- tried again

@given(parsers.parse('task 1 waits for repair after its step "{step}" raised 3 times'))
def _waits_after(scene, monkeypatch, step):
    world = world_of(scene)
    broken(scene, monkeypatch, step)
    until_it_waits(world)
    assert failed_runs(world, step) == 3
    waits_for_repair(world)


@given('the step "push" works again')
def _works_again(scene):
    scene.works = True


@when("the engine starts on another commit")
def _another_commit(scene):
    world = scene.update
    world.move_code()
    world.wait_exit(75)
    world.restart()
    until_it_waits(world, done=lambda: passed(world, "push"))


@when("an hour passes")
def _an_hour(scene):
    if scene.feature in ("service-down.feature", "digest.feature"):      # several repositories wait, and no push passes
        return scene.hour()
    world = scene.update
    world.advance(3601)
    until_it_waits(world, done=lambda: passed(world, "push"))


@when(parsers.parse('the owner answers task 1 with "{option}"'))
def _owner_answers(scene, option):
    world = scene.update
    inbox.answer_task(world.engine("alpha"), world.ref("alpha", 1), option)

    def stepped():      # the clock stands still: only the answer can bring the next try
        world.tick()
        return passed(world, "push")
    world.wait_until(stepped, what="the try the owner asked for")


@then('the step "push" of task 1 passes')
def _push_passes(scene):
    assert passed(scene.update, "push"), journal(scene.update).read()


# ---- a conflict, over the fake git

EPIC = f"{EPIC_REPOSITORY}#epic-9"


def epic_journal(scene):
    return Journal(EPIC_REPOSITORY, "epic-9", scene.ctx.folder / "state")


def epic_questions(scene):
    return [item for item in application.list_inbox(scene.ctx) if item["ref"] == EPIC]


@given("the epic branch and the target change the same line")
def _epic_conflicts(scene):
    conflict_steps.scripted(scene, 'epic_branch = true\nenabled_workflows = ["task", "epic"]\n')
    step_until_it_waits(scene, EPIC)        # the epic branch is made; the epic waits for its members
    branch = epics.pair(scene.ctx.engine, "9")[1]
    scene.ctx.world.move_target()
    for number in (1, 2):       # what `epics.members_in` reads
        journal_of_task(scene.ctx, number).append({"step": "merge", "result": "ok", "head": f"head-{number}", "source": "engine",
                                                    "data": {"target": branch, "merged": scene.ctx.world.remote[branch]}})


@given('the owner answers "retry" to the conflict and nobody mends it')
def _retry_unmended(scene):
    step_until_it_waits(scene, EPIC)
    [item] = epic_questions(scene)
    assert item["step"] == "base conflict", item
    application.answer_option(scene.ctx, item["qid"], "retry", None)


@when("the daemon steps the epic until it waits")
def _steps_the_epic(scene):
    step_until_it_waits(scene, EPIC)


@then('the inbox holds the question "base conflict" of the epic')
def _asked_again(scene):
    entries = epic_journal(scene).read()
    assert [item["step"] for item in epic_questions(scene)] == ["base conflict"], entries
    assert [e["asked"] for e in entries if "asked" in e] == ["base conflict"] * 2, entries
    assert not [e for e in entries if "repair" in e], entries


@given(parsers.parse("the worker of task 1 does not finish the merge in its first {count:d} runs for it"))
def _does_not_finish(scene, count):
    world, agent = scene.ctx.world, scene.ctx.engine.agent
    left_open = []

    def act(folder, run_):
        branch = world.worktrees[folder]
        if branch in world.unresolved and len(left_open) < count:
            left_open.append(run_)
            world.made[branch] = world.unresolved[branch]      # the fake commits for a run that is done: taken back, the merge stays open
    agent.acts[("worker", 1)] = [act]
    agent.effects[("worker", 1, 0)] = lambda world: world.move_target()      # the target moves while the first run writes the line


@then(parsers.parse("the worker of task 1 was run {count:d} times for the conflict"))
def _conflict_runs(scene, count):
    entries = journal_of_task(scene.ctx).read()
    assert len([e for e in entries if e.get("started") == "worker" and e.get("handle") and e.get("via") == "conflict"]) == count, entries
    assert not [e for e in entries if "repair" in e], entries
    [branch] = scene.ctx.world.unresolved       # the one merge that was left with a conflict
    assert not scene.ctx.engine.git.conflict(branch), entries
