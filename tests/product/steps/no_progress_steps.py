"""Steps of `product/task-workflow/no-progress.feature`: a worker scripted to commit or not and to ask a question, and what its runs ended as.
`scene` comes from conftest."""
import re
from functools import partial

from pytest_bdd import given, parsers, then

from vataga.engine import providers

from tests.product.steps.role_failed_steps import agent_of, script
from tests.product.steps.workflow_steps import BRANCH, ctx_of, journal, settings_of

DONE = ("done", {})


def question(text, options):
    """The data of a question: `options` is the phrase of the feature (`the option "a"`, `the options "a" and "b"`, `... and the kind "keys"`)."""
    kind = re.search(r' and the kind "([^"]+)"', options)
    ids = re.findall(r'"([^"]+)"', options.split(" and the kind")[0])
    return {"question": text, "options": [{"id": one, "label": one} for one in ids], **({"kind": kind.group(1)} if kind else {})}


def worker_asks(scene, work, text, options, after=None):
    script(scene, "worker", ("ask_owner", question(text, options)), *([after] if after else []))
    if work == "commits one file":
        ctx_of(scene).engine.agent.effects[("worker", 1, 0)] = lambda world: world.local.__setitem__(BRANCH, "local-2")
    else:
        assert work == "commits nothing", work


@given(parsers.re(r'the worker of task 1(?: on "[^"]+")? (?P<work>commits nothing|commits one file) and asks "(?P<text>[^"]*)" with (?P<options>.+) in its first run and finishes in its second'))
def _asks_then_done(scene, work, text, options):
    worker_asks(scene, work, text, options, DONE)


@given(parsers.re(r'the worker of task 1(?: on "[^"]+")? (?P<work>commits nothing|commits one file) and asks "(?P<text>[^"]*)" with (?P<options>.+) in every run'))
def _asks_every_run(scene, work, text, options):
    worker_asks(scene, work, text, options)


@given(parsers.re(r'the worker of task 1(?: on "[^"]+")? (?P<work>commits nothing|commits one file) and asks "(?P<text>[^"]*)" with (?P<options>(?!.* in (its first|every) run).+)'))
def _asks(scene, work, text, options):
    worker_asks(scene, work, text, options)


@given(parsers.parse('the repository\'s questions.continue_ids are "{ids}"'))
def _continue_ids(scene, ids):
    settings_of(ctx_of(scene), f'[repositories.demo.questions]\ncontinue_ids = ["{ids}"]\n')


@then(parsers.parse('the first run of the worker of task 1 ended "{result}"'))
def _first_run(scene, result):
    ended = [entry["result"] for entry in journal(scene.ctx).read() if entry.get("step") == "worker" and "result" in entry]
    assert ended and ended[0] == result, ended


@then("the orchestrator was not started for task 1")
def _no_orchestrator(scene):
    assert agent_of(scene).runs("orchestrator", 1) == 0


PROVIDERS = """
[providers.alpha]
kind = "api_key"
budget = 10
spent = 0
[providers.beta]
kind = "api_key"
budget = 10
spent = 0
[model_tiers]
one = "standard"
two = "standard"
"""


@given(parsers.parse('the worker may run on "{first}" and "{second}", in that order'))
def _models(scene, first, second):
    ctx = ctx_of(scene)
    settings_of(ctx, PROVIDERS + f'[roles.worker]\nmodels = ["{first}", "{second}"]\ntier_min = "local"\n')
    ctx.engine.choose = partial(providers.choose, state=ctx.engine.state)     # the real choice, over the models above


@given(parsers.parse('"{model}" is closed'))
def _closed(scene, model):
    settings_of(ctx_of(scene), f'[models]\nbanned = ["{model}"]\n')


def starts_of_worker(scene):
    return [entry for entry in journal(scene.ctx).read() if entry.get("started") == "worker" and entry.get("runs") == "agent"]


@then(parsers.parse('the second run of the worker of task 1 is on "{model}"'))
def _second_on(scene, model):
    starts = starts_of_worker(scene)
    assert len(starts) >= 2 and starts[1]["model"] == model, [entry.get("model") for entry in starts]


@then(parsers.parse('the second prompt of the worker of task 1 says that the previous run ended "{result}"'))
def _second_prompt(scene, result):
    prompts = [prompt for role, subject, prompt in agent_of(scene).prompts if (role, subject) == ("worker", 1)]
    assert len(prompts) >= 2 and f"Your previous run ended {result}" in prompts[1]
