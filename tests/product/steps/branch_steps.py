"""Steps of the branch-name feature, over the application layer (C3) and the fake world (C4); `scene` comes from conftest.

The machines of the fleet are one world: this machine is the one that reads (`beta` for a runner, the hub for the hub); `alpha`, where a blocker
works, is a replica journal under this machine's state, or nothing at all (a runner holds no journal of a task another machine works on).
"""
import tempfile
from pathlib import Path

import pytest
from pytest_bdd import given, parsers, then, when

from vataga import shipped
from vataga.engine import api, application, epics, run, settings
from vataga.engine.journal import Journal
from vataga.engine.ports import Pr
from vataga.engine.refs import Ref
from tests.product.steps.workflow_steps import REFERENCE, journal, serve, step_until_it_waits
from tests.product.world import REPOSITORY

OLD_TITLE = "Fix the list"
EPIC_SETTINGS = f'''
[repositories.{REPOSITORY}]
epic_branch = true
[workflows.epic]
id_pattern = "[A-Za-z0-9][A-Za-z0-9_-]*"
'''


def branch_step(scene, number):
    """`data` of the step `branch` of task `number`, the last time it ended `ok`."""
    found = [e for e in journal(scene.ctx, number).read() if e.get("step") == "branch" and e.get("result") == "ok"]
    assert found, f"the step branch of task {number} has not ended ok"
    return found[-1]["data"]


def facts_of(scene, number):
    return run.read(scene.ctx.engine, Ref(REPOSITORY, "task", str(number), ""), journal(scene.ctx, number).read())


def opened(world, number):
    """The open PRs of the world on the branches of task `number`."""
    return [pr for pr in world.prs.values() if pr.state == "open" and pr.branch.startswith(f"feat/sp-{number}")]


def start_with_pull_request(scene, number=1, titles=None):
    """A context in which task `number` has gone through to its open PR (and waits for the owner's yes on merge)."""
    scene.ctx = serve(scene.tmp, titles=titles)
    for _ in range(40):
        if not application.step_task(scene.ctx, f"{REPOSITORY}#{number}")["entries"]:
            break
    assert len(opened(scene.ctx.world, number)) == 1


def started_on(scene, number):
    """The base the worktree of task `number` was started on, after its step `branch` ran."""
    ref = Ref(REPOSITORY, "task", str(number), "")
    for _ in range(40):
        before = len(scene.ctx.world.prepared)
        run.step(scene.ctx.engine, ref)
        if any(e.get("step") == "branch" and e.get("result") == "ok" for e in journal(scene.ctx, number).read()):
            break
    else:
        pytest.fail(f"the step branch of task {number} did not run in 40 steps")
    return [base for task, base in scene.ctx.world.prepared if task == number][0]


# ---- the name is made once

@given(parsers.parse('the tracker shows task {number:d} with the title "{title}"'))
def _titled(scene, number, title):
    scene.ctx = serve(scene.tmp, titles={number: title})


@then(parsers.parse('the step branch of task {number:d} names the branch "{name}"'))
def _names(scene, number, name):
    assert branch_step(scene, number)["name"] == name


@given("task 1 is in work on its branch with an open pull request")
def _in_work(scene):
    start_with_pull_request(scene, 1, {1: OLD_TITLE})
    scene.name = branch_step(scene, 1)["name"]


@given("task 1 is renamed in the tracker")
@when("task 1 is renamed in the tracker")
def _renamed(scene):
    scene.ctx.world.titles[1] = "A title that says something else entirely"


@then("task 1 still works on the branch its journal names")
def _still(scene):
    name = branch_step(scene, 1)["name"]
    assert name == scene.name == "feat/sp-1/fix-the-list"
    assert facts_of(scene, 1).branch == name
    assert set(scene.ctx.world.worktrees.values()) == {name} and set(scene.ctx.world.remote) == {name}


@then("no second pull request was opened for task 1")
def _no_second(scene):
    assert len(scene.ctx.world.prs) == 1 and len(opened(scene.ctx.world, 1)) == 1


# ---- a blocker found by the branch its journal names

@given("task 2 is blocked by task 1 and task 1 has an open pull request")
def _blocked_with_pr(scene):
    start_with_pull_request(scene, 1, {1: OLD_TITLE})
    scene.name = branch_step(scene, 1)["name"]
    assert scene.ctx.world.blockers[2] == [1]


@when("the daemon reads task 2")
def _daemon_reads(scene):
    scene.ctx.world.queued = [1, 2]
    scene.ctx.daemon.poll()


@then("task 2 starts on the branch of task 1")
def _starts_on(scene):
    assert started_on(scene, 2) == scene.name


@given("task 2 is blocked by task 1")
def _blocked(scene):
    scene.ctx = serve(scene.tmp, titles={1: OLD_TITLE})
    assert scene.ctx.world.blockers[2] == [1]


@given("task 1 works on the machine alpha with an open pull request")
def _on_alpha(scene):
    """Task 1 works on alpha, on the branch its title gives, and its PR is open. Only alpha has its journal until a hub reads alpha's replica."""
    world = scene.ctx.world
    scene.name = "feat/sp-1/fix-the-list"
    world.remote[scene.name] = "head-1"
    world.prs[scene.name] = Pr(10, "open", "head-1", "main", scene.name, "https://pr")
    scene.alpha = {"step": "branch", "result": "ok", "data": {"target": "main", "name": scene.name, "base": "main"}, "source": "engine"}


@given("task 2 is held by the machine beta")
def _held_by_beta(scene):
    scene.ctx.world.queued = [2]            # this machine reads task 2 and has no journal of task 1


@when("beta reads task 2")
def _beta_reads(scene):
    """A runner holds no journal of a task another machine works on."""
    scene.ctx.daemon.poll()


@when("the hub reads task 2")
def _hub_reads(scene):
    """The hub holds the replica of every runner's journals."""
    Journal(REPOSITORY, "1", scene.ctx.folder / "state" / "fleet" / "replica" / "alpha").append(scene.alpha)
    scene.ctx.daemon.poll()


# ---- a task begun before the names were journalled

@given(parsers.parse('the journal of task 1 names the branch "{name}" only in its started entries'))
def _old_journal(scene, name):
    scene.ctx = serve(scene.tmp, titles={1: "A title written after the branch was made"})
    written = journal(scene.ctx, 1)
    written.append({"step": "take task", "result": "ok", "source": "engine"})
    written.append({"started": "worker", "handle": "h-0", "runs": "agent", "branch": name, "source": "engine"})
    written.append({"step": "branch", "result": "ok", "data": {"target": "main"}, "source": "engine"})
    scene.name = name


@when("the engine steps task 1")
def _step_once(scene):
    ref = Ref(REPOSITORY, "task", "1", "")
    for _ in range(10):
        run.step(scene.ctx.engine, ref)
        if scene.ctx.world.worktrees:
            return
    pytest.fail("task 1 made no worktree in 10 steps")


@then(parsers.parse('task 1 still works on "{name}"'))
def _works_on(scene, name):
    assert facts_of(scene, 1).branch == name and set(scene.ctx.world.worktrees.values()) == {name}


# ---- a task blocked before its round begins

@given("task 2 is blocked by task 1 and task 1 has no pull request")
def _blocked_no_pr(scene):
    scene.ctx = serve(scene.tmp)
    assert scene.ctx.world.blockers[2] == [1] and not scene.ctx.world.prs
    scene.ctx.world.queued = [2]            # task 1 does not run meanwhile: nothing else moves while the daemon dispatches


@when("the daemon dispatches")
def _dispatches(scene):
    scene.ctx.daemon.tick()


@then("the journal of task 2 is empty")
def _empty(scene):
    assert journal(scene.ctx, 2).read() == []


@then("task 2 shows as waiting: blocked by task 1")
def _waiting(scene):
    d = scene.ctx.daemon
    rows = api.listed_rows(scene.ctx)
    row = next(row for row in rows if row.reference == "demo#2")
    assert row.state == "waiting"
    assert row.step == "blocked by #1"


# ---- the epic branch

def settings_with(extra):
    folder = Path(tempfile.mkdtemp(prefix="engine-test-"))
    (folder / "engine.toml").write_text('[skills]\nadapter = "none"\n' + extra)
    return settings.load(None, machine_file=folder / "machine.toml", shipped=shipped.DIR)


def epic_world(scene, epic, title):
    scene.ctx = serve(scene.tmp, titles={epic: title}, loaded=settings_with(EPIC_SETTINGS))
    scene.ctx.world.members[epic] = []
    scene.epic = epic


@given(parsers.parse('epic {epic:d} has the title "{title}" and epic branches are on'))
def _epic_number(scene, epic, title):
    epic_world(scene, epic, title)


@given("the epics of the repository have ids of letters and digits")
def _letters(scene):
    scene.letters = True


@given(parsers.parse('epic "{epic}" has the title "{title}" and epic branches are on'))
def _epic_text(scene, epic, title):
    epic_world(scene, epic, title)


def make_the_epic_branch(scene):
    ref = Ref(REPOSITORY, "epic", str(scene.epic), "epic-")
    for _ in range(10):
        run.step(scene.ctx.engine, ref)
        if epics.pair(scene.ctx.engine, str(scene.epic)):
            return
    pytest.fail(f"the epic branch of epic {scene.epic} was not made in 10 steps")


@when(parsers.parse("the engine makes the epic branch of epic {epic:d}"))
def _make_number(scene, epic):
    make_the_epic_branch(scene)


@when(parsers.parse('the engine makes the epic branch of epic "{epic}"'))
def _make_text(scene, epic):
    make_the_epic_branch(scene)


def epic_branch_in_journal(scene):
    entries = Journal(REPOSITORY, f"epic-{scene.epic}", scene.ctx.folder / "state").read()
    return [e["epic_branch"] for e in entries if "epic_branch" in e and "step" not in e]


@then(parsers.parse('the journal of epic {epic:d} names the epic branch "{name}"'))
def _epic_named_number(scene, epic, name):
    assert epic_branch_in_journal(scene) == [name]


@then(parsers.parse('the journal of epic "{epic}" names the epic branch "{name}"'))
def _epic_named_text(scene, epic, name):
    assert epic_branch_in_journal(scene) == [name]
