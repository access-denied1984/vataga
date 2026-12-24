"""Restarted tasks: at the daemon's queue boundary, and the branch and folder of the new round."""
import time

from pytest_bdd import given, parsers, then, when

from vataga.engine import api, application, run
from vataga.engine.adapters.github import statuses_of
from vataga.engine.fleet import channel, runner, store
from vataga.engine.ports import Pr
from vataga.engine.refs import Ref
from tests.product.steps.workflow_steps import journal, serve
from tests.product.steps.branch_steps import settings_with, work_until_pull_request
from tests.product.world import REPOSITORY
from tests.engine import held_leases

FIRST = "feat/sp-1/task-1"
OTHER = f"{REPOSITORY}#1"


def step(ctx):
    return run.step(ctx.engine, Ref(REPOSITORY, "task", "1", ""))


def names(ctx):
    """The branches the step `branch` of task 1 named, oldest first."""
    return [e["data"]["name"] for e in journal(ctx, 1).read() if e.get("step") == "branch" and e.get("result") == "ok"]


def folder_of(ctx, branch):
    return next(folder for folder, made in ctx.world.worktrees.items() if made == branch)


def stop(ctx):
    """The owner stops task 1, and the engine takes the step that ends the round (and cleans up after it)."""
    written = journal(ctx, 1)
    written.append({"action": "stop", "aborted": [], "reason": "stopped by the owner", "source": "owner"})
    step(ctx)


def restart_task_1(ctx, keep=False):
    application.restart_task(ctx, OTHER, keep_branch=keep)


def take_again(ctx):
    before = len(names(ctx))
    for _ in range(20):
        step(ctx)
        if len(names(ctx)) > before:
            step(ctx)       # the node after `branch`: `close replaced PR`
            return
    raise AssertionError("the step branch did not run again")


def in_work(scene):
    scene.ctx = serve(scene.tmp)
    work_until_pull_request(scene.ctx, 1)
    scene.old = names(scene.ctx)[-1]
    scene.folder = folder_of(scene.ctx, scene.old)
    assert scene.old == FIRST


@given("task 1 was in work on its branch and the owner stopped it")
def was_in_work(scene):
    in_work(scene)
    stop(scene.ctx)


@given("the branch of task 1 is on the remote with an open pull request")
def on_remote(scene):
    assert scene.old in scene.ctx.world.remote and scene.ctx.world.prs[scene.old].state == "open"


@given(parsers.parse('a branch named like it with "{suffix}" at the end is already on the remote'))
def taken(scene, suffix):
    scene.ctx.world.remote[scene.old + suffix] = "head-of-somebody"


@given("the worktree of task 1 is kept for another reference")
def kept(scene):
    """Task 2 has a round under way on the branch of task 1: the cleanup after the stop left the worktree for it."""
    scene.ctx.world.worktrees[scene.folder] = scene.old
    written = journal(scene.ctx, 2)
    written.append({"step": "take task", "result": "ok", "source": "engine"})
    written.append({"branch": scene.old, "run": "released", "source": "engine"})


@given('task 1 was restarted once and works on its branch with "-r2" at the end')
def restarted_once(scene):
    in_work(scene)
    stop(scene.ctx)
    restart_task_1(scene.ctx)
    work_until_pull_request_again(scene)
    assert names(scene.ctx)[-1] == FIRST + "-r2"
    scene.folder = folder_of(scene.ctx, FIRST + "-r2")


def work_until_pull_request_again(scene):
    for _ in range(40):
        if not application.step_task(scene.ctx, OTHER)["entries"]:
            break
    assert scene.ctx.world.prs[names(scene.ctx)[-1]].state == "open"


@when("the owner restarts task 1")
def restarts(scene):
    restart_task_1(scene.ctx)


@when("the owner restarts task 1 and keeps its branch")
def restarts_keeping(scene):
    restart_task_1(scene.ctx, keep=True)


@when("the owner stops task 1 and restarts it")
def stops_and_restarts(scene):
    stop(scene.ctx)
    restart_task_1(scene.ctx)


@when("the owner stops task 1 and restarts it and keeps its branch")
def stops_and_restarts_keeping(scene):
    stop(scene.ctx)
    restart_task_1(scene.ctx, keep=True)


@when("the engine takes task 1 again")
def takes_again(scene):
    take_again(scene.ctx)


@then(parsers.parse('task 1 works on a branch named like its old branch with "{suffix}" at the end'))
@then(parsers.parse('task 1 works on a branch named like its first branch with "{suffix}" at the end'))
def works_on_suffixed(scene, suffix):
    name = FIRST + suffix
    assert names(scene.ctx)[-1] == name and name in scene.ctx.world.worktrees.values()


@then("the new branch started from the target, not from the old branch")
def from_target(scene):
    assert scene.ctx.world.started_from[names(scene.ctx)[-1]] == "main"


@then("the journal of task 1 names both branches")
def both(scene):
    assert names(scene.ctx) == [scene.old, scene.old + "-r2"]


@then("task 1 works in a folder other than its old one")
def other_folder(scene):
    assert folder_of(scene.ctx, names(scene.ctx)[-1]) != scene.folder


@then("the old worktree still holds the old branch")
def old_holds(scene):
    assert scene.ctx.world.worktrees[scene.folder] == scene.old


@then('task 1 works on the branch with "-r2" at the end in the folder it had')
def same_folder(scene):
    assert names(scene.ctx)[-1] == FIRST + "-r2"
    assert folder_of(scene.ctx, FIRST + "-r2") == scene.folder and scene.folder.endswith("-r2")


@then("task 1 works on the same branch as before")
def same_branch(scene):
    assert names(scene.ctx) == [scene.old, scene.old]


# ---- the status for review

STATUSES = 'queue = "queue"\ntaken = "taken"\ndone = "done"\n'


def serve_statuses(scene, extra=""):
    scene.ctx = serve(scene.tmp, extra=f"[repositories.{REPOSITORY}.statuses]\n{STATUSES}{extra}")


@given("the tracker of the repository has a status for review")
def has_review(scene):
    serve_statuses(scene, 'review = "in-review"\n')


@given("the tracker of the repository has no status for review")
def has_no_review(scene):
    serve_statuses(scene)


def stop_in_queue(ctx):
    """The owner stops task 1 and puts it back in the queue's status, so that what it shows next is what the engine set."""
    stop(ctx)
    ctx.world.labels[1] = "queue"


@given("task 1 has an open pull request and the owner stopped it")
def open_and_stopped(scene):
    if scene.ctx is None:
        scene.ctx = serve(scene.tmp)
    work_until_pull_request(scene.ctx, 1)
    scene.old = names(scene.ctx)[-1]
    assert scene.old == FIRST
    scene.folder = folder_of(scene.ctx, scene.old)
    stop_in_queue(scene.ctx)
    on_remote(scene)


@given("the pull request of task 1 was merged and the owner stopped it")
def merged_and_stopped(scene):
    work_until_pull_request(scene.ctx, 1)
    branch = names(scene.ctx)[-1]
    found = scene.ctx.world.prs[branch]
    scene.ctx.world.prs[branch] = Pr(found.number, "merged", found.head, found.base, branch, found.url)
    stop_in_queue(scene.ctx)


@then(parsers.parse("the tracker shows task 1 with the status {status}"))
def shows(scene, status):
    expected = scene.ctx.engine.tracker.statuses["review"] if status == "for review" else status
    assert scene.ctx.world.labels[1] == expected


@then("the engine never asked the tracker for a status it has not got")
def never_asked(scene):
    mapped = statuses_of(scene.ctx.engine.loaded, REPOSITORY)
    assert scene.ctx.world.asked and not [event for _, event in scene.ctx.world.asked if event not in mapped]


@given("task 1 was restarted on a fresh branch and its old branch has an open pull request")
def restarted_with_pr(scene):
    was_in_work(scene)
    on_remote(scene)
    restart_task_1(scene.ctx)


@given(parsers.parse('the owner stopped task 1 right after it named its branch with "{suffix}" at the end'))
def stopped_after_naming(scene, suffix):
    """The fresh round journals its branch, and the owner stops it before its step `close replaced PR` runs."""
    before = len(names(scene.ctx))
    for _ in range(20):
        step(scene.ctx)
        if len(names(scene.ctx)) > before:
            break
    assert names(scene.ctx)[-1] == FIRST + suffix
    assert [e for e in journal(scene.ctx, 1).read() if e.get("step")][-1]["step"] == "branch"
    stop(scene.ctx)


@then("the old pull request is closed with a comment that names the fresh branch")
def closed_with_note(scene):
    old = scene.ctx.world.prs[scene.old]
    assert old.state == "closed"
    (number, note), = scene.ctx.world.closed_prs
    assert number == old.number and note == f"Task #1 was started again on {names(scene.ctx)[-1]}; this branch is kept as it was."
    assert [e.get("data") for e in journal(scene.ctx, 1).read() if e.get("step") == "close replaced PR" and e.get("result") == "ok"] == [{"closed_pr": number}]


@then("the old branch is still on the remote")
def old_on_remote(scene):
    assert scene.old in scene.ctx.world.remote


@then("the pull request of task 1 is still open")
def still_open(scene):
    assert scene.ctx.world.prs[scene.old].state == "open" and not scene.ctx.world.closed_prs
    assert [e["result"] for e in journal(scene.ctx, 1).read() if e.get("step") == "close replaced PR"][-1] == "none"


# ---- two machines over one world

@given("task 1 is held by the machine beta and the owner stopped it")
def held_by_beta(scene, monkeypatch):
    """Alpha is the hub and holds the lease for beta, which is online; beta has worked task 1 and stopped it."""
    scene.ctx = serve(scene.tmp / "alpha", name="alpha", hub=True)
    scene.ctx.state = scene.ctx.folder / "state"      # a relayed action reads the hub's commands there
    value = scene.ctx.loaded.value
    # beta answers when the test delivers; only a task of a pulled repository is held by a machine
    given = {"hub.relay_wait": 0, f"repositories.{REPOSITORY}.core": "pull"}
    monkeypatch.setattr(scene.ctx.loaded, "value", lambda path: given[path] if path in given else value(path))
    scene.beta = serve(scene.tmp / "beta", world=scene.ctx.world, name="beta")
    work_until_pull_request(scene.beta, 1)
    stop(scene.beta)
    state = scene.ctx.folder / "state"
    store.save_machine(state, store.Machine("beta", "synthetic", store.now_text(), None))
    held_leases.hold(state, OTHER, "beta")
    assert channel.heartbeat(state, "beta", "synthetic", {}, api.datetime.now().astimezone())


@when("the owner restarts task 1 and keeps its branch on the machine alpha")
def restarts_on_alpha(scene):
    sent = application.restart_task(scene.ctx, OTHER, keep_branch=True)
    command, = store.pending(scene.ctx.folder / "state", "beta")
    assert sent == {"command": command.id, "state": "sent"} and command.kind == "restart"
    outcome, detail = runner.HANDLERS[command.kind](scene.beta.daemon, command.args)
    assert (outcome, detail["status"]) == ("ok", 200)


@then("the journal of task 1 on beta holds the restart that keeps the branch")
def beta_holds(scene):
    last = journal(scene.beta, 1).read()[-1]
    assert last["restart"] is True and last["keep_branch"] is True
    assert not journal(scene.ctx, 1).read()


@given("the queue takes tasks in the owner's order and task 2 is not named in it")
def order(scene):
    scene.ctx = serve(scene.tmp, loaded=settings_with('[queue]\ntake = "order"\norder = []\n'))
    scene.ctx.world.blockers[2] = []
    scene.ctx.world.queued = [2]


@given("task 2 was in work and the owner stopped it")
def stopped(scene):
    if scene.ctx is None:
        scene.ctx = serve(scene.tmp, loop=True)
        scene.ctx.world.queued = [2]
    written = journal(scene.ctx, 2)
    written.append({"step": "take task", "result": "ok", "source": "engine"})
    written.append({"action": "stop", "aborted": [], "reason": "stopped by the owner", "source": "owner"})


@given("task 1 is open and blocks task 2")
def blocked(scene):
    assert scene.ctx.world.states[1] == "open" and scene.ctx.world.blockers[2] == [1]


@when("the owner restarts task 2")
def restart(scene):
    application.restart_task(scene.ctx, f"{REPOSITORY}#2")
    scene.ctx.daemon.poll()


@then("no agent was started for task 2")
def no_agent(scene):
    assert not [s for s in scene.ctx.engine.agent.starts if s[1] == 2]


@then("no slot is held for task 2")
def no_slot(scene):
    assert f"{REPOSITORY}#2" not in scene.ctx.daemon.busy
    assert not scene.ctx.daemon.flying.get(f"{REPOSITORY}#2", 0)


@then("the worker of task 2 is started")
def worker(scene):
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        scene.ctx.daemon.tick()
        if any(s[:2] == ("worker", 2) for s in scene.ctx.engine.agent.starts):
            return
        time.sleep(0.01)
    assert False, "worker did not start before the deadline"
