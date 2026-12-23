"""Steps of the `@task-1193` examples of `product/task-workflow/run-ended.feature`: a run refused for a cause outside the model runs again.

The fake world's agent ends a run `failed` with a failure kind (`Agent.failures`, `Agent.by_model`); a scene that names the models of the
worker chooses among them as the machine does (`providers.choose` over the holds under the engine's state). A step of the daemon is
one `run.step` and the daemon's own `settle`, which is where a run refused again and again is given to the owner. `scene` comes from conftest.
"""
import json
import shutil
from datetime import timedelta
from functools import partial

import pytest
from pytest_bdd import given, parsers, then, when

from vataga.engine import application, holds, providers, run
from vataga.engine.decisions import End
from tests.product.steps import hold_steps
from tests.product.steps.lost_steps import steps_until_it_waits
from tests.product.steps.role_failed_steps import agent_of, script
from tests.product.steps.workflow_steps import REFERENCE, ctx_of, journal, settings_of
from tests.product.world import REF1

MACHINE = """
[providers.nous]
kind = "api_key"
agent = "hermes"
budget = 10
spent = 0
[providers.laptop]
kind = "api_key"
budget = 10
spent = 0
[providers.claude]
kind = "api_key"
budget = 10
spent = 0
[roles.worker]
models = {models}
tier_min = "local"
[model_tiers]
solar = "standard"
hermes = "standard"
qwen = "standard"
"""
ROUNDS = 40
LIMIT = 5       # `daemon.lost_limit`, shipped


def failure(kind):
    return {"kind": kind, "scope": None, "retry_after": None, "stage": None, "detail": f"{kind} refused"}


def failed(kind):
    return "failed", {"reason": f"{kind} refused"}, failure(kind)


def choosing(scene, monkeypatch, models):
    """The worker has `models`, chosen as the machine chooses them (the holds under the engine's state); no adapter is asked what it can do."""
    ctx = ctx_of(scene)
    scene.models = models
    listed = "[" + ", ".join(f'"{model}"' for model in models) + "]"
    settings_of(ctx, MACHINE.format(models=listed))
    monkeypatch.setattr(run, "capability_lacks", lambda *args, **kwargs: None)
    ctx.engine.choose = partial(providers.choose, state=ctx.engine.state)
    return ctx


def aborted(scene, step="worker"):
    return [entry for entry in journal(scene.ctx).read() if entry.get("aborted") == step]


def daemon_step(scene):
    """What the daemon does for one pass of task 1: the engine's step, then its own rules for the outcome."""
    ctx = scene.ctx
    outcome = run.step(ctx.engine, REF1)
    ctx.daemon.settle(REFERENCE, outcome)
    return outcome


# ---- the worker's runs

@given(parsers.parse('the models of the worker are "{first}" and then "{second}"'))
def _models(scene, monkeypatch, first, second):
    choosing(scene, monkeypatch, [first, second])


@given(parsers.re(r'the worker of task 1 on "(?P<model>[^"]+)" ends with the failure kind "(?P<kind>[^"]+)"'))
def _on_model(scene, model, kind):
    agent_of(scene).by_model[("worker", 1, model)] = failed(kind)


@given(parsers.parse('the worker of task 1 ends with the failure kind "{kind}" on each of them'))
def _on_each(scene, kind):
    for model in scene.models:
        agent_of(scene).by_model[("worker", 1, model)] = failed(kind)


@given(parsers.parse('the worker of task 1 ended with the failure kind "{kind}" {times:d} times and then finishes'))
def _ended_then_finishes(scene, kind, times):
    ctx_of(scene)
    script(scene, "worker", *[("failed", {"reason": kind})] * times, ("done", {}))
    agent_of(scene).failures.update({("worker", 1, run_number): failure(kind) for run_number in range(times)})


@given(parsers.parse('the worker of task 1 ended with the failure kind "{kind}" {times:d} times in a row and ends so again'))
def _ended_again_and_again(scene, kind, times):
    ctx_of(scene)
    script(scene, "worker", ("failed", {"reason": kind}))
    agent_of(scene).failures.update({("worker", 1, run_number): failure(kind) for run_number in range(ROUNDS)})
    for _ in range(ROUNDS):
        if len(aborted(scene)) == times:
            return
        daemon_step(scene)
    pytest.fail(f"the worker was not refused {times} times in {ROUNDS} steps")


@given(parsers.parse('the worker of task 1 ends with the failure kind "{kind}" in its first run and finishes in its second'))
def _first_run(scene, kind):
    ctx_of(scene)
    script(scene, "worker", ("failed", {"reason": kind}), ("done", {}))
    agent_of(scene).failures[("worker", 1, 0)] = failure(kind)


@given(parsers.parse('the worker of task 1 ends with the failure kind "{kind}"'))
def _ends(scene, kind):
    ctx_of(scene)
    script(scene, "worker", ("failed", {"reason": kind}))
    agent_of(scene).failures.update({("worker", 1, run_number): failure(kind) for run_number in range(ROUNDS)})


@given("the worker of task 1 leaves a result whose verdict is not one of its verdicts")
def _invalid(scene):
    ctx_of(scene)
    script(scene, "worker", ("approved", {}))


@given("the settings hold an edge from the worker back to the worker when the result of the worker is failed")
def _back_edge(scene):
    settings_of(ctx_of(scene), '[workflows.task.edges."worker: failed again"]\nfrom = "worker"\nto = "worker"\nwhen = "result == \'failed\'"\n')


@given(parsers.parse('the settings hold an edge from the worker to the end "{end}" when the failure of the worker is "{kind}"'))
def _kind_edge(scene, end, kind):
    settings_of(ctx_of(scene), f'[workflows.task.edges."worker: {kind} {end}"]\nfrom = "worker"\nto = "{end}"\n'
                               f"when = \"data('worker', 'failure') == '{kind}'\"\n")


# ---- a held provider

@given(parsers.parse('the provider "{provider}" is held for "{kind}" and every model of the worker is of "{named}"'))
def _held_provider(scene, monkeypatch, provider, kind, named):
    assert provider == named
    ctx = choosing(scene, monkeypatch, [f"{provider}:solar", f"{provider}:hermes"])
    holds.hold(ctx.engine.state, ctx.loaded, f"{provider}:solar", {**failure(kind), "scope": "provider"}, "handle", ctx.engine.now())


# ---- stepping

@when(parsers.parse("the daemon steps task 1 {times:d} times"))
def _steps_times(scene, times):
    for _ in range(times):
        daemon_step(scene)


@when("the daemon steps task 1")
def _steps(scene):
    if getattr(scene, "update", None) is not None:      # the same words are said in the update world (`lost_steps`)
        return steps_until_it_waits(scene.update)
    before = len(aborted(scene))
    for _ in range(ROUNDS):
        daemon_step(scene)
        if len(aborted(scene)) > before:
            return
    pytest.fail("the worker was not refused again")


@when(parsers.parse('the worker of task 1 on "{model}" finishes with a valid result'))
def _valid(scene, monkeypatch, model):
    ctx = choosing(scene, monkeypatch, [model])
    ctx.engine.state.mkdir(parents=True, exist_ok=True)
    shutil.copy(hold_steps.state_of(scene) / holds.HOLDS, ctx.engine.state / holds.HOLDS)       # the row of holds the example began with
    script(scene, "worker", ("done", {}))
    for _ in range(ROUNDS):
        if agent_of(scene).runs("worker", 1) and any(e.get("step") == "worker" and e.get("result") == "done" for e in journal(ctx).read()):
            return
        application.step_task(ctx, REFERENCE)
    pytest.fail("the worker did not finish")


# ---- what was recorded

@then(parsers.parse('the worker of task 1 is started on "{model}"'))
def _started_on(scene, model):
    starts = [found for role, subject, found in agent_of(scene).models if (role, subject) == ("worker", 1)]
    assert starts[-1] == model and len(starts) >= 2, starts


@then(parsers.parse('the journal of task 1 records the worker as aborted for "{kind}"'))
def _aborted_for(scene, kind):
    assert [entry.get("cause") for entry in aborted(scene)][:1] == [kind], aborted(scene)


@then("the journal of task 1 holds no new aborted entry of the worker")
def _no_aborted(scene):
    assert aborted(scene) == []


@then(parsers.parse('the journal of task 1 holds a failed result of the worker with the failure kind "{kind}"'))
def _failed_result(scene, kind):
    found = [entry for entry in journal(scene.ctx).read() if entry.get("step") == "worker" and entry.get("result") == "failed"]
    assert found and found[-1]["data"]["failure"] == kind, found


@then(parsers.parse('"{model}" is open for the worker of task 2'))
def _open_for_another(scene, model):
    ctx = scene.ctx
    verdicts = {one.model: one for one in providers.status("worker", ctx.loaded, ctx.engine.now(), state=ctx.engine.state)}
    assert verdicts[model].open, verdicts[model]


@then(parsers.parse('the streak of the hold of "{provider}" is {streak:d}'))
def _streak(scene, provider, streak):
    rows = json.loads((scene.ctx.engine.state / holds.HOLDS).read_text())
    assert rows[provider]["streak"] == streak


@then(parsers.parse('task 1 ended at "{end}"'))
def _ended_at(scene, end):
    decision = run.step(scene.ctx.engine, REF1).decision
    assert decision == End(end) or (isinstance(decision, End) and decision.reason == end), decision


# ---- the work of an interrupted run goes on (`@task-1195`)

def interrupted(scene, kind, session, scope="model", model="nous:solar"):
    """The worker on `model` ends `failed` with `kind`, naming `session`; one more run of it is wanted."""
    agent = agent_of(scene)
    agent.by_model[("worker", 1, model)] = ("failed", {"reason": f"{kind} refused"}, {**failure(kind), "scope": scope})
    agent.sessions[("worker", 1, model)] = session
    scene.worker_runs = getattr(scene, "worker_runs", 1) + 1


@given(parsers.re(r'the worker of task 1 on "(?P<model>[^"]+)" ends with the failure kind "(?P<kind>[^"]+)"(?P<only> for the model only)? in the session "(?P<session>[^"]+)"'))
def _in_session(scene, model, kind, only, session):
    ctx_of(scene)
    interrupted(scene, kind, session, "model", model)


@given(parsers.parse('the worker of task 1 on "{model}" ended with the failure kind "{kind}" in the session "{session}"'))
def _ended_in_session(scene, monkeypatch, model, kind, session):
    choosing(scene, monkeypatch, ["nous:solar", "nous:hermes"])
    interrupted(scene, kind, session, "model", model)


@given(parsers.parse('its resumed run on "{model}" ended with the failure kind "{kind}"'))
def _resumed_ended(scene, model, kind):
    ctx, agent = scene.ctx, agent_of(scene)
    agent.by_model[("worker", 1, model)] = failed(kind)
    scene.worker_runs += 1
    now = ctx.engine.now()
    ctx.engine.now = lambda: now + timedelta(seconds=scene.later)
    scene.later = 0
    agent.effects[("worker", 1, 1)] = lambda world: setattr(scene, "later", 3601)      # the hold of the first refusal is over when the resumed run ends


@given(parsers.parse('the worker of task 1 is to resume the session "{session}"'))
def _to_resume(scene, monkeypatch, session):
    choosing(scene, monkeypatch, ["nous:solar", "nous:hermes"])
    interrupted(scene, "limit", session)


@given(parsers.parse('the client refuses to resume "{session}"'))
def _refuses(scene, session):
    agent_of(scene).refuses.add(session)
    scene.worker_runs += 1      # the refused run, then the run that starts afresh


def bridge_lost_run(scene, monkeypatch):
    """The real adapter run of the example (`adapter_steps`), killed with no exit code, is the first run of the worker in this world."""
    choosing(scene, monkeypatch, ["nous:solar", "nous:hermes"])
    agent = agent_of(scene)
    original_start, original_result, original_lost = agent.start, agent.result, agent.lost
    lost_handles = set()

    def start(spec, handle=None):
        first = spec.role == "worker" and agent.runs("worker", 1) == 0
        original_start(spec, handle)
        if first:
            lost_handles.add(handle)

    monkeypatch.setattr(agent, "start", start)
    monkeypatch.setattr(agent, "result", lambda handle: scene.run.agent.result(scene.run.handle) if handle in lost_handles else original_result(handle))
    monkeypatch.setattr(agent, "lost", lambda handle: "process gone" if handle in lost_handles else original_lost(handle))
    scene.worker_runs = 2


def worker_starts(scene):
    return [(model, resume) for (role, subject, model), (_, _, resume) in zip(agent_of(scene).models, agent_of(scene).resumes)
            if (role, subject) == ("worker", 1)]


@then(parsers.parse('the worker of task 1 is started on "{model}" resuming the session "{session}"'))
def _started_resuming_on(scene, model, session):
    assert worker_starts(scene)[-1] == (model, session), worker_starts(scene)


@then(parsers.parse('the worker of task 1 is started resuming the session "{session}"'))
def _started_resuming(scene, session):
    assert worker_starts(scene)[-1][1] == session, worker_starts(scene)


@then(parsers.parse('the worker of task 1 is started on "{model}" with no session to resume'))
def _started_afresh_on(scene, model):
    assert worker_starts(scene)[-1] == (model, None), worker_starts(scene)


@then("the worker of task 1 is started with no session to resume")
def _started_afresh(scene):
    assert len(worker_starts(scene)) >= 2 and worker_starts(scene)[-1][1] is None, worker_starts(scene)


@then(parsers.parse('its prompt says that its last turn was cut off by "{kind}"'))
def _prompt_says(scene, kind):
    prompt = [one for role, subject, one in agent_of(scene).prompts if (role, subject) == ("worker", 1)][-1]
    assert f"cut off ({kind}:" in prompt, prompt
