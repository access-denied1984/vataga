"""Stacking scenarios over the daemon, workflow, and shared fake world."""
from dataclasses import replace

from pytest_bdd import given, when, then

from vataga.engine import run
from vataga.engine.ports import Pr
from vataga.engine.refs import Ref
from tests.product.steps.branch_steps import facts_of, started_on, work_until_pull_request
from tests.product.steps.workflow_steps import serve
from tests.product.world import REPOSITORY


def branch(n):
    return f"feat/sp-{n}/task-{n}"


def setup(scene, epic=False):
    scene.ctx = serve(scene.tmp, extra='stack_in_epic = true\nepic_branch = true\n' if epic else '')
    w = scene.ctx.world
    w.states[3] = 'open'
    w.blockers[3] = [1, 2]
    w.queued = [3]
    w.ancestry = set()
    for n in (1, 2):
        w.prs[branch(n)] = Pr(n, 'open', f'head-{n}', 'main', branch(n), '')
        w.remote[branch(n)] = f'head-{n}'
    if epic:
        w.queued = [9]
        w.members[9] = [1, 2, 3]
        w.parents.update({1: 9, 2: 9, 3: 9})
        from vataga.engine import epics
        assert epics.route(scene.ctx.engine, Ref(REPOSITORY, 'task', '3', ''), 3, False) is not None


@given('tasks 1, 2 and 3 are in epic 9, which stacks its tasks')
def epic(scene):
    setup(scene, True)


@given('task 3 is blocked by tasks 1 and 2')
def blocked(scene):
    if scene.ctx is None:
        setup(scene)


@given('the pull request of task 2 holds the head of the pull request of task 1')
def contains(scene):
    scene.ctx.world.ancestry.add(('head-1', 'head-2'))


@given('the pull requests of tasks 1 and 2 hold nothing of each other')
def independent(scene):
    assert not scene.ctx.world.ancestry


@given('the pull request of task 2 holds an older head of the pull request of task 1')
def old(scene):
    scene.ctx.world.ancestry.add(('old-head-1', 'head-1'))
    scene.ctx.world.ancestry.add(('old-head-1', 'head-2'))


@when('the daemon reads task 3')
def reads(scene):
    scene.ctx.daemon.poll()


@then('task 3 starts on the branch of task 2')
def starts(scene):
    assert started_on(scene, 3) == branch(2)


@then('task 3 waits, blocked by tasks 1 and 2')
def waits(scene):
    assert facts_of(scene, 3).blocked == (1, 2)


@then('no agent was started for task 3')
def no_agent(scene):
    scene.ctx.daemon.tick()
    assert not any(number == 3 for _, number, _ in scene.ctx.engine.agent.starts)


@given('task 3 is blocked by tasks 1 and 2 and began on the branch of task 2')
def begun(scene):
    setup(scene)
    contains(scene)
    assert started_on(scene, 3) == branch(2)


@given('the pull request of task 3 is open on the branch of task 2')
def has_pr(scene):
    work_until_pull_request(scene.ctx, 3)
    assert scene.ctx.world.prs[branch(3)].base == branch(2)


@given('task 3 has no pull request yet')
def no_pr(scene):
    assert branch(3) not in scene.ctx.world.prs


@when('the pull request of task 1 gets a new commit that task 2 does not hold')
def new_head(scene):
    w = scene.ctx.world
    w.prs[branch(1)] = replace(w.prs[branch(1)], head='new-head-1')


@when('the engine steps task 3')
def step(scene):
    run.step(scene.ctx.engine, Ref(REPOSITORY, 'task', '3', ''))


@when('the engine steps task 3 until it opens its pull request')
def open_pr(scene):
    work_until_pull_request(scene.ctx, 3)


@then('the pull request of task 3 is still on the branch of task 2')
@then('the pull request of task 3 is opened on the branch of task 2')
def pr_base(scene):
    assert scene.ctx.world.prs[branch(3)].base == branch(2)


@given('the pull request of task 2 is closed')
def closed(scene):
    w = scene.ctx.world
    w.prs[branch(2)] = replace(w.prs[branch(2)], state='closed')


@then('task 3 is wanted on the target, blocked by tasks 1 and 2')
def wanted_on_target(scene):
    found = facts_of(scene, 3)
    assert (found.wanted, found.blocked) == ('main', (1, 2))
