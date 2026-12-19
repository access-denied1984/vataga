"""Steps of the task-workflow features, over the application layer (C3) and the fake world (C4). `serve`, `journal` and `reach_the_ask` are
shared with the other step modules; `scene` comes from conftest. The task is stepped through `application.step_task`, so the examples run on whichever executor the workflow uses."""
from types import SimpleNamespace

import pytest
from pytest_bdd import given, parsers, then, when

from vataga import shipped
from vataga.engine import application, daemon, inbox, settings
from vataga.engine.journal import Journal
from vataga.engine.ports import Pr
from tests.product.world import REPOSITORY, build

REFERENCE = f"{REPOSITORY}#1"
BRANCH = "feat/sp-1/x"


def serve(folder, verdicts=None, extra=""):
    """The context of a daemon over a fake world in `folder`, read once. `extra`: more settings for the machine's engine.toml."""
    folder.mkdir(exist_ok=True)
    (folder / "machine.toml").write_text("")
    (folder / "engine.toml").write_text(f'[skills]\nadapter = "none"\n[repositories.{REPOSITORY}]\nengine = "new"\ntracker = "github:a/b"\n{extra}')
    loaded = settings.load(None, machine_file=folder / "machine.toml", shipped=shipped.DIR) if extra else None
    world, engine = build(folder, verdicts, *([loaded] if loaded else []))
    found = daemon.Daemon(folder / "machine.toml", state=folder / "state", connect=lambda loaded, name: engine, log=lambda text: None)
    found.poll()
    return SimpleNamespace(daemon=found, loaded=found.loaded, engine=engine, world=world, folder=folder, answered=False)


def ctx_of(scene):
    """The daemon of the scene, made on first use: a step that scripts a role or sets a setting comes before the one that steps the task."""
    if scene.ctx is None:
        scene.ctx = serve(scene.tmp)
    return scene.ctx


def settings_of(ctx, text):
    """The settings with `text` added to the repository's `engine.toml`, read again as the daemon reads them when the file changes."""
    file = ctx.folder / "engine.toml"
    file.write_text(file.read_text() + text)
    ctx.daemon.reload(force=True)
    ctx.loaded = ctx.engine.loaded = ctx.daemon.loaded


def plan(scene):
    """What the `Given` steps gathered: the settings text and the scripts of the roles, by (role, task)."""
    if not hasattr(scene, "plan"):
        scene.plan = {"extra": "", "verdicts": {}}
    return scene.plan


def running(scene):
    """The daemon over the fake world, made from the plan on first use."""
    if scene.ctx is None:
        gathered = plan(scene)
        scene.ctx = serve(scene.tmp, gathered["verdicts"], gathered["extra"])
    return scene.ctx


def journal(ctx, number=1):
    """The journal of task `number` (a `Journal`; `.read()` gives its entries)."""
    return Journal(REPOSITORY, number, ctx.folder / "state")


def reviews(scene):
    """The `reviewer` results of task 1, oldest first."""
    return [entry for entry in journal(scene.ctx).read() if entry.get("step") == "reviewer" and "result" in entry]


def step_until_it_waits(scene, reference=REFERENCE):
    """Step the task (task 1) until a step adds nothing: it waits (for the owner's yes, or for a change)."""
    for _ in range(40):
        if not application.step_task(scene.ctx, reference)["entries"]:
            return
    pytest.fail(f"{reference} did not settle in 40 steps")


def reviewers_started(scene):
    return [start for start in scene.ctx.engine.agent.starts if start[:2] == ("reviewer", 1)]


@given("task 1 is reviewed and its pull request waits for the owner's yes on merge")
def reach_the_ask(scene):
    scene.ctx = serve(scene.tmp)
    step_until_it_waits(scene)
    assert len(reviews(scene)) == 1 and inbox.qid_of(REFERENCE, journal(scene.ctx).read())
    scene.starts = len(reviewers_started(scene))


@when("the engine steps task 1 again")
def _step_again(scene):
    application.step_task(scene.ctx, REFERENCE)


@when("the branch of task 1 gets a new commit")
def _new_commit(scene):
    world = scene.ctx.world
    world.remote[BRANCH] = "head-2"
    world.prs[BRANCH] = Pr(10, "open", "head-2", "main", BRANCH, "https://pr")


@when("the engine steps task 1 until it waits")
def _step_until_waits(scene):
    running(scene)
    step_until_it_waits(scene)


@then("the review of task 1 is not started again")
def _not_again(scene):
    assert len(reviewers_started(scene)) == scene.starts == 1 and len(reviews(scene)) == 1


@then("task 1 was reviewed twice")
def _twice(scene):
    assert len(reviewers_started(scene)) == 2 and len(reviews(scene)) == 2


@then("the second review is recorded for the new head")
def _new_head(scene):
    assert [entry["head"] for entry in reviews(scene)] == ["head-1", "head-2"]


@given("the checks of task 1 fail every time")
def _checks_fail(scene):
    scene.ctx = serve(scene.tmp)
    scene.ctx.world.checks_result = "failed"


@then(parsers.re(r"the (?P<role>worker|reviewer|orchestrator) of task 1 was run (?P<count>\d+) times?"))
def _role_runs(scene, role, count):
    assert scene.ctx.engine.agent.runs(role, 1) == int(count)
