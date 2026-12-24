"""Steps of the rule "The owner is told of a hold only when it holds work back" (`product/task-workflow/run-ended.feature`): a daemon over the fake
world with the providers "nous" and "laptop", holds written at one fixed moment, findings waiting for the orchestrator, and the notices of journal 0
read as the inbox lists them. What the scenario says is gathered first and applied, in order, when the world is first needed, since the models of
a role are set in the settings once. `scene` comes from conftest."""
import time
from datetime import datetime, timezone

from pytest_bdd import given, parsers, then, when

from vataga.engine import application, findings, holds, inbox, run
from vataga.engine.daemon import RATE_LIMITED
from vataga.engine.journal import Journal
from tests.product.patience import WAIT
from tests.product.steps import hold_steps
from tests.product.steps.digest_steps import Phone
from tests.product.steps.update_steps import Reads
from tests.product.steps.workflow_steps import ctx_of, settings_of
from tests.product.world import REPOSITORY

NOW = hold_steps.NOW
FINDINGS = "[repository_defaults]\nworkflows = [\"task\", \"finding\"]\n"
ANSWERED = "[repository_defaults.questions]\nanswered_by = \"orchestrator\"\n"
PROVIDERS = """
[providers.nous]
kind = "api_key"
budget = 10
spent = 0
[providers.laptop]
kind = "api_key"
budget = 10
spent = 0
[model_tiers]
solar = "standard"
hermes = "standard"
qwen = "standard"
"""


def plan(scene):
    if not hasattr(scene, "hold_plan"):
        scene.hold_plan = SimpleActions()
    return scene.hold_plan


class SimpleActions:
    def __init__(self):
        self.models, self.actions, self.ctx = ["nous:solar", "nous:hermes", "laptop:qwen"], [], None
        self.extra = ""


def act(scene, action):
    """Do `action(ctx)` now when the world is made, else when it is."""
    found = plan(scene)
    if found.ctx is not None:
        action(found.ctx)
    else:
        found.actions.append(action)


def world(scene):
    found = plan(scene)
    if found.ctx is None:
        models = ", ".join(f'"{model}"' for model in found.models)
        found.ctx = ctx = ctx_of(scene)
        settings_of(ctx, PROVIDERS + f'[roles.orchestrator]\nmodels = [{models}]\ntier_min = "local"\n' + FINDINGS + ANSWERED + found.extra)
        ctx.engine.now = lambda: NOW
        ctx.engine.state = ctx.engine.state
        from functools import partial
        from vataga.engine import providers
        ctx.engine.choose = partial(providers.choose, state=ctx.engine.state)
        ctx.daemon.stats = Reads(None)
        scene.ctx = ctx
        for action in found.actions:
            action(ctx)
    return found.ctx


def state_of(ctx):
    return ctx.engine.state


def hold(ctx, model, kind, scope, reset=None):
    holds.hold(state_of(ctx), ctx.loaded, model, hold_steps.failure(kind, scope, reset), "handle", NOW)


def step_daemon(scene):
    ctx = world(scene)
    ctx.daemon.poll()
    ctx.daemon.tick()
    end = time.monotonic() + WAIT
    while ctx.daemon.busy and time.monotonic() < end:        # the steps run in the pool; a tick harvests the ones that ended
        time.sleep(0.005)
        ctx.daemon.tick()


def notices(scene):
    ctx = world(scene)
    return [ask["asked"] for ask in inbox.open_asks(Journal(REPOSITORY, 0, state_of(ctx)).read())]


# ---- the models and the holds

@given(parsers.parse('the models of the orchestrator are "{first}" and "{second}"'))
def _models(scene, first, second):
    plan(scene).models = [first, second]


@given(parsers.parse('the provider "{provider}" is held for "{kind}" and "{model}" is open'))
def _held_one_open(scene, provider, kind, model):
    act(scene, lambda ctx: hold(ctx, f"{provider}:solar", kind, "provider"))


@given(parsers.parse('the provider "{provider}" is held for "{kind}" and every model of the orchestrator is of "{same}"'))
def _held_every(scene, provider, kind, same):
    assert provider == same
    plan(scene).models = [f"{provider}:solar", f"{provider}:hermes"]
    act(scene, lambda ctx: hold(ctx, f"{provider}:solar", kind, "provider"))


@given(parsers.parse('the provider "{provider}" is held for "{kind}" and the inbox holds the notice "{text}"'))
def _held_and_told(scene, provider, kind, text):
    act(scene, lambda ctx: hold(ctx, f"{provider}:solar", kind, "provider"))
    step_daemon(scene)
    assert text in notices(scene), notices(scene)


@when(parsers.parse('the provider "{provider}" is held for "{kind}"'))
def _held(scene, provider, kind):
    act(scene, lambda ctx: hold(ctx, f"{provider}:solar", kind, "provider"))


@given(parsers.parse('the model "{model}" is held for "{kind}" until "{moment}"'))
def _model_held(scene, model, kind, moment):
    act(scene, lambda ctx: hold(ctx, model, kind, "model", hold_steps.at_time(moment).timestamp()))


@when(parsers.parse('the hold of "{key}" reopens'))
def _reopens(scene, key):
    act(scene, lambda ctx: holds.release(state_of(ctx), key))


@given(parsers.parse("both providers are held and {count:d} findings wait for the orchestrator"))
def _both_held(scene, count):
    for model in ("nous:solar", "laptop:qwen"):
        act(scene, lambda ctx, model=model: hold(ctx, model, "limit", "provider"))
    _findings(scene, count)


@when(parsers.parse('the provider "{provider}" is held for "{kind}" and a task waits for it'))
def _held_and_waited_for(scene, monkeypatch, provider, kind):
    plan(scene).extra = f'[telegram]\nvia = "none"\n[roles.worker]\nmodels = ["{provider}:solar"]\ntier_min = "local"\n'
    monkeypatch.setattr(run, "capability_lacks", lambda *args, **kwargs: None)
    ctx = world(scene)
    scene.phone = ctx.daemon.notifier = Phone()
    hold(ctx, f"{provider}:solar", kind, "provider")
    step_daemon(scene)


@when("10 minutes pass")
def _ten_minutes(scene):
    step_daemon(scene)      # the tasks meet the holds
    world(scene).daemon.clock = lambda: time.time() + 600
    step_daemon(scene)


# ---- what waits, and what the daemon and GitHub do

@given(parsers.parse("{count:d} findings wait for the orchestrator"))
def _findings(scene, count):
    for number in range(count):
        found = findings.make(f"vataga/engine/run.py:{100 + number}", f"defect {number}", f"why {number}")
        act(scene, lambda ctx, found=found: findings.enter(ctx.engine, found, task=1))


@given("a finding waits for the orchestrator")
def _finding(scene):
    _findings(scene, 1)


@given("journal 0 of the repository holds the GitHub rate-limit notice")
def _rate_limited(scene):
    def pause(ctx):
        ctx.daemon.stats = Reads(NOW.timestamp() + 600)
        ctx.daemon.pause_reads()
    act(scene, pause)


@when("GitHub's reset time has passed")
def _reset(scene):
    act(scene, lambda ctx: setattr(ctx.daemon, "stats", Reads(None)))


@when("the daemon steps")
def _steps(scene):
    step_daemon(scene)


@when(parsers.parse("the daemon steps {count:d} times"))
def _steps_times(scene, count):
    for _ in range(count):
        step_daemon(scene)


@given(parsers.parse('the inbox holds 1 problem of "{provider}"'))
def _a_problem(scene, monkeypatch, provider):
    _held_and_waited_for(scene, monkeypatch, provider, "auth")      # a refused login is in the inbox at once
    _one_problem(scene, provider)


@when("the owner answers \"seen\" to it")
def _seen(scene):
    [item] = inbox.problem_items(state_of(world(scene)), "inbox")
    inbox.answerer_of(item.qid)(world(scene).daemon, item.qid, "seen", None)


# ---- the inbox

def holds_notice(scene, text):
    """The step `the inbox holds the notice "<text>"` of a scenario of this rule (core_steps keeps the step and calls it)."""
    assert text in notices(scene), notices(scene)


@then(parsers.parse('the inbox holds no notice "{text}"'))
def _no_notice(scene, text):
    assert not [asked for asked in notices(scene) if asked.startswith(text)], notices(scene)


@then("the inbox holds the GitHub rate-limit notice")
def _holds_rate(scene):
    assert [asked for asked in notices(scene) if asked.startswith(RATE_LIMITED)], notices(scene)


@then("the inbox holds no notice")
def _holds_nothing(scene):
    assert notices(scene) == []


def problems_of(scene, provider):
    return [item for item in inbox.problem_items(state_of(world(scene)), "inbox") if item.title == provider]


@then(parsers.parse('the inbox holds 1 problem of "{first}" and 1 problem of "{second}"'))
def _problem_of_each(scene, first, second):
    assert [len(problems_of(scene, first)), len(problems_of(scene, second))] == [1, 1], inbox.problem_items(state_of(world(scene)), "inbox")


@then(parsers.re(r'the inbox holds 1 problem of "(?P<provider>[^"]+)"$'))
def _one_problem(scene, provider):
    assert len(problems_of(scene, provider)) == 1, inbox.problem_items(state_of(world(scene)), "inbox")


@then(parsers.parse('the inbox holds no problem of "{provider}"'))
def _no_problem(scene, provider):
    step_daemon(scene)      # a release is seen at the daemon's next tick
    assert problems_of(scene, provider) == []


def of_findings(scene):
    return [item for item in application.list_inbox(world(scene)) if item["ref"] not in (f"{REPOSITORY}#0", f"{REPOSITORY}#1")]     # the notices of journal 0 and task 1 (the fake tracker's card) are not the findings'


@then("the inbox holds no question of the findings")
def _no_question(scene):
    assert not [item for item in of_findings(scene) if item["question"]], of_findings(scene)


@then("the inbox holds no notice of the findings")
def _no_finding_notice(scene):
    assert of_findings(scene) == []
