"""Queue examples for findings, using the daemon and its controlled agent."""
from pytest_bdd import given, then, when

from tests.engine.test_daemon import Machine, REPOSITORY
from tests.engine import test_run as base
from tests.engine.test_finding_workflow import Git, Tracker
from vataga.engine import findings, inbox, run
from vataga.engine.journal import Journal


@given('the repository runs the workflows "task" and "finding"')
def workflows(scene):
    scene.tmp.mkdir()
    scene.machine = Machine(scene.tmp, '[repository_defaults]\nworkflows = ["task", "finding"]\n[queue]\nparallel = 1\n')
    world = base.World(scene.tmp)
    agent = base.Agent(world, {"orchestrator": [("escalate", {"question": "What next?", "options": [{"id": "a", "label": "A"}]})]})
    def step(engine, ref):
        scene.machine.refs.append(ref.text())
        if ref.workflow == "finding":
            finding_engine = run.Engine(engine.loaded, REPOSITORY, Tracker(), base.Host(world), Git(world), agent, state=scene.machine.state, choose=base.PICK)
            return run.step(finding_engine, ref)
        scene.machine.calls.append(int(ref.id))
        return scene.machine.script(engine, int(ref.id))
    scene.machine.step = step
    scene.daemon = scene.machine.daemon()


@given('the queue runs at most 1 agent at once')
def parallel(scene):
    assert scene.daemon.value('queue.parallel') == 1


@given('task 2 has a running agent')
def running(scene):
    scene.machine.tracker.add(2)
    scene.daemon.tick()
    assert scene.daemon.held_slots() == 1


@given('a finding at "a.py:1" was entered')
def entered(scene):
    scene.ref, _ = findings.enter(scene.machine.connect(scene.daemon.loaded, REPOSITORY), findings.make('a.py:1', 'seen', 'why'))
    scene.daemon.poll()
    assert scene.ref.text() in scene.daemon.known


@given('a finding at "a.py:1" waits for the owner')
def waiting(scene):
    entered(scene)
    for _ in range(30):
        scene.daemon.tick()
        if inbox.open_ask(Journal(REPOSITORY, scene.ref.name(), scene.machine.state).read()):
            break
    assert scene.ref.text() in scene.machine.refs
    assert inbox.open_ask(Journal(REPOSITORY, scene.ref.name(), scene.machine.state).read())
    assert scene.daemon.held_slots() == 0


@given('task 2 is in Now')
def task(scene):
    scene.machine.tracker.add(2)
    scene.daemon.poll()


@when('the daemon takes a step')
def tick(scene):
    scene.daemon.tick()


@then('no agent was started for the finding')
def no_finding(scene):
    assert scene.ref.text() not in scene.machine.refs


@then('an agent was started for task 2')
def task_started(scene):
    assert 2 in scene.machine.calls and scene.daemon.held_slots() == 1
    assert inbox.open_ask(Journal(REPOSITORY, scene.ref.name(), scene.machine.state).read())
