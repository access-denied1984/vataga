"""Steps of the `@task-1121`, `@task-1122` and `@task-1127` scenarios of `product/queue/update.feature`.

They run a real `Core` over the shared fake world and move the code ref, so the rules about what
holds an update are exercised against the engine: a running agent, an in-flight step, the `daemon.update_wait`
deadline and the new daemon taking over the chat run.
"""
import json
import os
import threading
import time

from types import SimpleNamespace

from pytest_bdd import given, parsers, then, when

from vataga.dispatch.application.ready import record_event
from vataga.engine import inbox, processes, run
from vataga.engine.agent import FINISHED, RUNNING
from vataga.engine.chat import hold_sends, outbox
from vataga.engine.daemon import NOT_UPDATED, RESTART_CODE, close_newer
from vataga.engine.journal import Journal
from tests.engine import shell_agent
from tests.product.patience import WAIT
from tests.product.update_world import UpdateWorld, before_worker


def world_of(scene, repositories=("alpha",)):
    """The world of the scenario, made at its first step. In `core.feature` the repositories are pulled: the core steps them, the daemon only runs."""
    if getattr(scene, "update", None) is None:
        scene.update = UpdateWorld(scene.tmp, repositories=repositories)
    return scene.update


def drive(world, predicate, what, timeout=WAIT):
    """Turn the world until the predicate holds (the core's own turns are the clock)."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if world.exit_code is not None:
            raise AssertionError(f"the daemon exited while waiting for {what}")
        world.tick()
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError(f"timed out waiting for {what}")


def recorded(world, repository, number, step="worker", result="done"):
    entries = world.daemon.journal(world.engine(repository), world.ref(repository, number)).read()
    return any(e.get("step") == step and e.get("result") == result for e in entries)


def at_the_worker(world, repository, number):
    """Whether the last step the task recorded is one that leads to its worker."""
    engine = world.engine(repository)
    entries = world.daemon.journal(engine, world.ref(repository, number)).read()
    last = next((e["step"] for e in reversed(entries) if e.get("step") and e.get("result")), None)
    return last in before_worker(engine.loaded, engine.repository)


def worker_runs(world, repository, number):
    handle = world.worker(repository, number)
    return handle is not None and world.agent.poll(handle) == RUNNING


def worker_starts(world, number):
    return sum(1 for role, task, _ in world.agent.starts if role == "worker" and task == number)


def last_handle(world, repository, number, role):
    for found_role, found_number, handle in reversed(world.agent.starts):
        if found_role == role and found_number == number:
            return handle
    return None


# Rule: An update does not wait for a run


@given("task 1 is in work and its worker runs")
def _task_1_worker_runs(scene):
    if scene.feature == "lost-run.feature":      # the engine's fake world: no daemon thread and no real process
        from tests.product.steps.kept_lost_steps import runs
        return runs(scene, "worker")
    world = world_of(scene, ("alpha",))
    drive(world, lambda: worker_runs(world, "alpha", 1) and not world.in_flight("alpha#1"),
          "task 1's worker to run with its step harvested")
    assert world.exit_code is None


@when("the code of the daemon moves")
def _code_moves(scene):
    world = scene.update
    scene.worker_starts = {1: worker_starts(world, 1), 2: worker_starts(world, 2)}
    world.move_code(tick=False)
    if world.busy():
        # a step is in flight: the daemon sees the move but holds the update; it does not exit yet
        world.tick()
        assert world.exit_code is None, world.exit_code


@when("the daemon takes a tick")
def _takes_a_tick(scene):
    world = scene.update
    world.tick()


@then("the daemon exits to start again on the new code")
def _exited(scene):
    world = scene.update
    assert world.exit_code == RESTART_CODE, world.exit_code
    assert world.remote.head() == world.new_commit


@then("the worker of task 1 still runs")
def _worker_still_runs(scene):
    world = scene.update
    assert worker_runs(world, "alpha", 1)


@given("the owner's message to task 1 is being answered by a chat turn")
def _chat_turn(scene):
    world = world_of(scene, ("alpha",))
    drive(world, lambda: worker_runs(world, "alpha", 1), "task 1's worker to run")
    world.agent.finish(world.worker("alpha", 1))
    drive(world, lambda: (world.turn(), recorded(world, "alpha", 1))[1], "the worker result to be recorded")
    # let task 1 finish its reviewer so the only run in flight is the chat turn
    def settled():
        world.turn()
        reviewer = last_handle(world, "alpha", 1, "reviewer")
        if reviewer is not None and world.agent.poll(reviewer) == RUNNING:
            world.agent.finish(reviewer)
        if (reviewer is not None and world.agent.poll(reviewer) == FINISHED
                and recorded(world, "alpha", 1, "open PR", "ok")
                and "alpha#1" not in world.busy()):
            world.tick()
            return "alpha#1" not in world.busy()
        return False

    drive(world, settled, "task 1 to settle to a waiting state")
    world.send_chat("alpha", 1, "hello there", flush=True)
    world.wait_until(lambda: (world.chat_turn() is not None
                             and world.agent.poll(world.chat_turn()["handle"]) == RUNNING),
                     what="the chat turn to run")
    world.settle()
    world.tick()                # the step that ended meanwhile is harvested
    def chat_start_finished():
        gate = hold_sends(world.state)
        if gate is None:
            return False
        gate.close()
        return True

    world.wait_until(chat_start_finished, what="the chat start gate to be released")
    # the task is idle (its reviewer is done); the only run in flight is the chat turn
    assert "alpha#1" not in world.busy()
    assert world.exit_code is None


@when("the chat turn ends and a new daemon starts")
def _chat_ends_new_daemon(scene):
    world = scene.update
    world.interrupt_old_chat_flush()
    assert not any(e.get("state") == "replied" for e in outbox(world.engine("alpha"), world.ref("alpha", 1)).read())
    world.finish_chat()
    world.restart()
    drive(world, lambda: (world.turn(), any(message["state"] == "replied" for message in world.outbox("alpha", 1).values()))[1],
          "the reply to be recorded")


@then("the reply of the turn is recorded once")
def _reply_recorded_once(scene):
    world = scene.update
    messages = world.outbox("alpha", 1)
    assert len(messages) == 1, messages
    message = next(iter(messages.values()))
    assert message["state"] == "replied", message
    assert message["reply"] == "echo: " + world.chat_turn()["spec"].prompt, message
    entries = outbox(world.engine("alpha"), world.ref("alpha", 1)).read()
    assert sum(1 for e in entries if e.get("state") == "replied") == 1, entries


@then("the message was sent once")
def _sent_once(scene):
    world = scene.update
    assert len(world.agent.chat_turns) == 1, world.agent.chat_turns


# Rule: An update holds the repositories only while a step is in flight


@given("the repositories alpha and beta each have a task whose next step starts a worker")
def _two_repositories_at_their_worker(scene):
    world = world_of(scene, ("alpha", "beta"))
    world.block_worker_step("alpha", 1)
    world.block_worker_step("beta", 2)
    drive(world, lambda: ("alpha#1" in world.busy() and "beta#2" in world.busy()
                         and at_the_worker(world, "alpha", 1) and at_the_worker(world, "beta", 2)),
          "both worker steps to be in flight and both tasks at the step before their worker")
    assert world.exit_code is None


@given("the worker of task 2 of beta has finished")
def _beta_worker_finished(scene):
    world = scene.update
    world.release("beta", 2)                    # let beta's blocked worker step start the worker
    drive(world, lambda: worker_runs(world, "beta", 2) and "beta#2" not in world.busy(),
          "beta's worker to run with its step harvested")
    world.agent.finish(world.worker("beta", 2))  # finished; the daemon has not ticked to record it
    assert world.exit_code is None


@given("a step of task 1 of alpha is in flight")
def _alpha_step_in_flight(scene):
    world = scene.update
    assert "alpha#1" in world.busy()
    assert world.worker("alpha", 1) is None
    assert world.exit_code is None


@then("no worker is started in alpha or in beta")
def _no_new_worker(scene):
    world = scene.update
    assert worker_starts(world, 1) == scene.worker_starts[1], worker_starts(world, 1)
    assert worker_starts(world, 2) == scene.worker_starts[2], worker_starts(world, 2)


@then("the result of the worker of task 2 of beta is recorded")
def _beta_result_recorded(scene):
    world = scene.update
    # the move's tick submitted the harvest of the finished worker; give the daemon its turns to record it
    drive(world, lambda: recorded(world, "beta", 2), "beta's finished worker to be recorded")
    _no_new_worker(scene)


@when("the step of task 1 of alpha ends")
def _alpha_step_ends(scene):
    world = scene.update
    world.release("alpha", 1)
    if world.core is not None:          # the core's step: its thread ends, and the core's next turn applies the outcome
        world.core.flights["alpha#1"].future.result(timeout=10)
        world.tick()
        if world.core.holds_for_update():       # its door updates the code at a turn that finds no step in flight
            world.wait_exit(RESTART_CODE)
        return
    world.wait_exit(RESTART_CODE)
    assert world.remote.head() == world.new_commit


# Rule: A step that does not end in time does not hold the update


@given("a step of task 1 is in flight and does not end")
def _step_in_flight_and_never_ends(scene):
    world = world_of(scene, ("alpha",))
    world.block("alpha", 1)
    drive(world, lambda: "alpha#1" in world.busy(), "task 1's step to be in flight")
    assert world.exit_code is None


@when("daemon.update_wait seconds pass")
def _update_wait_passes(scene):
    world = scene.update
    wait = world.daemon.value("daemon.update_wait")
    # just before the deadline the step is still in flight: the update holds the repositories
    world.advance(wait - 1)
    world.tick()
    assert world.exit_code is None, world.exit_code
    # past the deadline the update no longer waits for the step: it exits on the new code
    world.advance(2)
    world.tick()

@given("a step of task 2 is in flight and does not end")
def _task_two_blocked(scene):
    scene.update.stop()
    scene.update = UpdateWorld(scene.tmp / "stop", repositories=("alpha", "beta"))
    world = scene.update
    world.block("beta", 2)
    drive(world, lambda: worker_runs(world, "alpha", 1) and "beta#2" in world.busy(),
          "the worker and blocked step")


@when("the daemon is told to stop")
def _told_to_stop(scene):
    from vataga.dispatch.adapters.serve import serve_until_stopped
    world = scene.update
    said, stop, scene.exits = [], threading.Event(), []
    world.core.log = said.append
    scene.serving = threading.Thread(target=serve_until_stopped, args=(world.core, stop, scene.exits.append), daemon=True)
    scene.serving.start()
    stop.set()
    world.wait_until(lambda: any("the stop waits" in line for line in said), what="the core to note the stop")


@when("daemon.stop_wait seconds pass")
def _stop_wait_passes(scene):
    world = scene.update
    assert scene.serving.is_alive() and not scene.exits       # it still waits for the step
    world.advance(world.core.value("daemon.stop_wait"))


@then("the daemon has exited")
def _has_exited(scene):
    scene.serving.join(WAIT)
    assert not scene.serving.is_alive() and scene.exits == [0]


@given("daemon.stop_wait is 120")
def _stop_wait_setting(scene):
    scene.tmp.mkdir(parents=True, exist_ok=True)
    scene.machine = scene.tmp / "machine.toml"
    scene.machine.write_text("")
    (scene.tmp / "engine.toml").write_text("[daemon]\nstop_wait = 120\n")


@when("the engine writes the unit of its daemon")
def _write_unit(scene, monkeypatch):
    from vataga.engine import daemon
    monkeypatch.setattr(daemon, "clone_runtime", lambda loaded: None)
    scene.unit = daemon.install(scene.machine, scene.tmp / "units").read_text()


@then('the unit holds "TimeoutStopSec=150" and "OOMPolicy=continue"')
def _unit_stop_settings(scene):
    assert "TimeoutStopSec=150" in scene.unit
    assert "OOMPolicy=continue" in scene.unit


@then('it still holds "KillMode=process"')
def _unit_kill_mode(scene):
    assert "KillMode=process" in scene.unit


# Rule: A daemon takes over the runs of the daemon before it


@given("the state folder of a running agent written by the release before this one, with no format")
def _state_of_the_release_before(scene):
    scene.runs = scene.tmp / "agents"
    home = scene.runs / "old-handle"
    home.mkdir(parents=True)
    scene.work = str(scene.tmp / "work")
    (home / "agent.json").write_text(json.dumps({
        "pid": os.getpid(), "started": processes.process_start(os.getpid()), "folder": scene.work, "role": "worker",
        "model": "claude:sonnet", "run_token": "token", "created": 1.0}))


@when("this release reads it")
def _release_reads_it(scene):
    agent = shell_agent.agent(scene.runs)
    [home] = scene.runs.iterdir()
    scene.read = (home.name, processes.read_launch(home)["folder"], agent.poll(home.name))


@then("it finds the handle, the folder and the state of the run")
def _finds_the_run(scene):
    assert scene.read == ("old-handle", scene.work, RUNNING)


@given("the worker of task 1 runs with a state whose format is newer than this release knows")
def _worker_of_a_newer_release(scene):
    world = world_of(scene, ("alpha",))
    drive(world, lambda: worker_runs(world, "alpha", 1) and "alpha#1" not in world.busy(),
          "task 1's worker to run with its step harvested")
    scene.handle = world.worker("alpha", 1)
    home = world.agent.home(scene.handle)
    home.mkdir(parents=True, exist_ok=True)
    (home / "agent.json").write_text(json.dumps({"format": processes.FORMAT + 1}))
    scene.newer_release = True
    world.restart()


@when("the daemon steps task 1 until it waits")
def _steps_until_waiting(scene):
    if scene.feature == "machine-needs.feature":
        from tests.product.steps.needs_steps import step_until_the_worker_waits
        return step_until_the_worker_waits(scene)
    if scene.feature == "lost-run.feature":
        from tests.product.steps.kept_lost_steps import steps
        return steps(scene)
    # Only step-failed uses this branch; earlier examples retain their dispatch.
    if scene.feature == "step-failed.feature":
        if scene.ctx is not None:       # the conflict over a real git: no daemon world
            from tests.product.steps.workflow_steps import step_until_it_waits
            return step_until_it_waits(scene)
        from tests.product.steps.repair_steps import until_it_waits
        return until_it_waits(scene.update)
    world = scene.update
    if not getattr(scene, "newer_release", False):      # the same words in the daemon-death examples: a run that was lost
        from tests.product.steps.lost_steps import steps_until_it_waits
        return steps_until_it_waits(world)
    journal = world.daemon.journal(world.engine("alpha"), world.ref("alpha", 1))
    drive(world, lambda: (world.turn(), any("waiting" in e and "newer release" in e["reason"] for e in journal.read()))[1]
          and "alpha#1" not in world.busy(), "task 1 to wait")
    for _ in range(3):
        world.wake("alpha#1", "answered")
        world.tick()


@then("no second worker was started for task 1")
def _no_second_worker(scene):
    assert worker_starts(scene.update, 1) == 1


@then("task 1 waits because a newer release started its run")
def _task_waits_for_newer(scene):
    world = scene.update
    entries = world.daemon.journal(world.engine("alpha"), world.ref("alpha", 1)).read()
    assert entries[-1].get("waiting") == "worker", entries[-1]
    assert entries[-1]["reason"] == f"a newer release started the run {scene.handle}"


@then("the inbox holds one notice that names the run")
def _one_notice(scene):
    world = scene.update
    found = [e for e in Journal("alpha", 0, world.state).read() if e.get("asked") == run.NEWER_RUNS]
    assert len(found) == 1 and scene.handle in found[0]["reason"], found


# Rule: Each notice of the daemon is listed and closed on its own
# The daemon's own calls give and close the notices; no tick runs between them, since a tick of a daemon whose code is
# current closes a refusal by itself (`Daemon.close_refusal`).

REFUSED, NEWER, PAUSED, IDLE, REVOKED = "a refused update", "newer runs", "a paused read", "a queue that stands still", "a refused machine"


def kind_of(asked):
    from vataga.engine.daemon import IDLE as IDLE_ASK, RATE_LIMITED
    from vataga.engine.fleet.runner import REVOKED as REVOKED_ASK
    for prefix, kind in ((NOT_UPDATED, REFUSED), (run.NEWER_RUNS, NEWER), (RATE_LIMITED, PAUSED), (IDLE_ASK, IDLE),
                         (REVOKED_ASK, REVOKED)):
        if asked.startswith(prefix):
            return kind
    return asked


def notices(scene):
    return Journal("alpha", 0, world_of(scene).state)


def shown(scene):
    """The kinds of the notices of journal 0 the inbox lists for alpha (`inbox.listing`)."""
    world = world_of(scene)
    rows = inbox.listing(world.state, lambda repository: world.engines.get(repository))
    return sorted(kind_of(row.step) for row in rows if row.id == "0" and row.reference.startswith("alpha"))


class Reads:
    """GitHub's requests as the front reads them: paused until `until`, or not paused (None)."""
    def __init__(self, until):
        self.until, self.remaining = until, 3

    def paused_until(self, reserve):
        return self.until


def github_says(world, remaining):
    """What GitHub last said of the account alpha reads through: `remaining` requests, reset in ten minutes of the world's clock."""
    core, now = world.core, world.clock()
    core.intake.store.set_reserve(core.intake.account_name(core.engine("alpha"), "host", "github"), remaining, now + 600, now)


def reads_paused(world):
    github_says(world, 3)
    world.core.watch_paused_reads()


def reads_go_on(world):
    github_says(world, 5000)
    world.core.watch_paused_reads()


def idle_core(world):
    """The core's facts for `watch_idle`: a slot is free and a task could start, but none has started for long."""
    core, value = world.core, world.core.value
    core.value = lambda key: 60 if key == "daemon.idle_notice" else value(key)
    core.may_start = lambda repository: True
    core.free_for = lambda repository: 1
    core.started["alpha"] = 0.0
    record_event(core.store, "retry", "alpha", "alpha#1", {}, 0.0)
    return core


def give(scene, kind):
    world = world_of(scene)
    daemon = world.daemon
    if kind == REFUSED:
        daemon.not_updated(world.engine("alpha"), "main", None, "the local branch main has diverged from origin/main")
    elif kind == NEWER:
        run.newer_run(SimpleNamespace(engine=world.engine("alpha")), scene.handle)
    elif kind == PAUSED:
        reads_paused(world)
    elif kind == IDLE:
        idle_core(world).watch_idle("alpha", 1000.0)
    elif kind == REVOKED:
        from vataga.engine.fleet.runner import Runner
        Runner.notice(SimpleNamespace(loaded=SimpleNamespace(value=lambda key: "https://hub.example"), noticed=False), daemon)
    else:
        raise AssertionError(f"no notice {kind!r}")


@given(parsers.parse("the daemon gave the notice of {first} and then the notice of {second}"))
def _gave_two(scene, first, second):
    give(scene, first)
    give(scene, second)


@given("an earlier release gave the notice of a refused update without a token")
def _gave_legacy(scene):
    notices(scene).append({"asked": NOT_UPDATED, "options": {}, "head": None, "reason": "ref main: refused", "source": "daemon"})


@given("an earlier release gave the notice of newer runs without a token")
def _gave_legacy_newer(scene):
    notices(scene).append({"asked": run.NEWER_RUNS, "options": {}, "head": None, "handles": [scene.handle],
                           "reason": f"update this machine's release, or wait for the newer one: {scene.handle}", "source": "daemon"})


@given("an earlier daemon gave the notice of a paused read")
def _earlier_daemon_paused(scene):
    world = world_of(scene)
    give(scene, PAUSED)
    world.restart()


@given("an earlier release without a token gave the notice of a paused read")
def _earlier_release_paused(scene):
    from vataga.engine.daemon import RATE_LIMITED
    notices(scene).append({"asked": f"{RATE_LIMITED}: reads paused until 2026-12-22T10:00:00+00:00", "options": {}, "head": None,
                           "reason": "GitHub has 3 requests left", "source": "daemon"})


@given("an earlier daemon gave the notice of a queue that stands still")
def _earlier_daemon_idle(scene):
    world = world_of(scene)
    give(scene, IDLE)
    world.restart()


@when("a step of the repository starts")
def _step_starts(scene):
    world_of(scene).core.moving("alpha")


@when("the daemon gives the notice of newer runs again for another run")
def _newer_again(scene):
    run.newer_run(SimpleNamespace(engine=world_of(scene).engine("alpha")), "another-run")


@when("the daemon reads with no pause")
def _reads_unpaused(scene):
    reads_go_on(world_of(scene))


@when("the update of the daemon goes through")
def _update_goes_through(scene):
    world = world_of(scene)
    world.daemon.close_refusal(world.engine("alpha"), "new-head")


@when("no task waits on a run of a newer release any more")
def _newer_runs_end(scene):
    world = world_of(scene)
    (world.agent.home(scene.handle) / "agent.json").write_text(json.dumps({"format": processes.FORMAT}))
    close_newer(world.engine("alpha"))          # as the core does after a pass (`Core.run_jobs`)


@when(parsers.parse("the cause of the notice of {kind} is over"))
def _cause_over(scene, kind):
    world = world_of(scene)
    if kind == REFUSED:
        _update_goes_through(scene)
    elif kind == PAUSED:
        reads_go_on(world)
    elif kind == IDLE:
        world.core.moving("alpha")
    else:
        raise AssertionError(f"no cause of {kind!r}")


@when("the hub refuses the machine again")
def _refused_again(scene):
    give(scene, REVOKED)


@when(parsers.parse('the owner answers the notice of newer runs with "{option}"'))
def _owner_sees_newer(scene, option):
    entries = notices(scene).read()
    qids = dict(zip(inbox.qids_of("alpha#0", entries), inbox.open_asks(entries)))
    [qid] = [qid for qid, asked in qids.items() if asked["asked"] == run.NEWER_RUNS]
    inbox.see_notice(world_of(scene).engine("alpha"), qid, option)


@then(parsers.parse("the inbox shows the notice of {one} and the notice of {other}"))
def _shows_both(scene, one, other):
    assert shown(scene) == sorted([one, other])


@then("each notice of the daemon carries a token of its own")
def _own_tokens(scene):
    tokens = [asked.get("token") for asked in inbox.open_asks(notices(scene).read())]
    assert all(tokens) and len(set(tokens)) == len(tokens), tokens


@then(parsers.parse("the inbox shows only the notice of {kind}"))
def _shows_only(scene, kind):
    assert shown(scene) == [kind]


@then("the inbox shows no notice of the daemon")
def _shows_none(scene):
    assert shown(scene) == []
