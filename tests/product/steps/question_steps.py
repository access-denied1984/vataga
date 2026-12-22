"""Steps of `product/inbox/question-answer.feature`: the question a role asks, and who may be sent a result. `scene` comes from conftest."""
from pytest_bdd import given, parsers, then

from tests.product.steps import settings_steps
from tests.product.steps.role_failed_steps import agent_of, script
from tests.product.steps.workflow_steps import BRANCH, ctx_of

EDGE = "worker: failed orchestrator"
WHO = "who?"


def asking(*ids, label=None):
    return ("ask_owner", {"question": WHO, **({"options": [{"id": i, "label": label or i} for i in ids]} if ids else {})})


RUNS = 6


def worked(scene):
    """The worker commits in every run before it asks: a question of a worker that did no work is no progress (ADR 0011), not a question held to its shape."""
    for run in range(RUNS):
        ctx_of(scene).engine.agent.effects[("worker", 1, run)] = lambda world, run=run: world.local.__setitem__(BRANCH, f"local-{run + 2}")


def first_then_done(scene, first):
    worked(scene)
    script(scene, "worker", first, ("done", {}))


@given('the worker of task 1 asks "who?" without options in its first run and finishes in its second')
def _no_options(scene):
    first_then_done(scene, asking())


@given(parsers.parse('the worker of task 1 asks "who?" with the options "{first}" and "{second}" in its first run and finishes in its second'))
def _with_options(scene, first, second):
    first_then_done(scene, asking(first, second))


@given(parsers.parse('the worker of task 1 asks "who?" with an option whose label is {length:d} characters long in its first run and finishes in its second'))
def _long_label(scene, length):
    first_then_done(scene, asking("by-hand", label="x" * length))


@given('the worker of task 1 asks "who?" without options in every run')
def _never(scene):
    worked(scene)
    script(scene, "worker", asking())


def second_prompt_of_the_worker(scene):
    prompts = [prompt for role, subject, prompt in agent_of(scene).prompts if (role, subject) == ("worker", 1)]
    assert len(prompts) >= 2, "the worker was not run twice"
    return prompts[1]


@then("the second prompt of the worker says that the question has no options")
def _says_no_options(scene):
    assert "the question has no options" in second_prompt_of_the_worker(scene)


@then(parsers.parse('the second prompt of the worker says that "{option}" is an option of the engine'))
def _says_engine_option(scene, option):
    assert f'"{option}" is an option of the engine' in second_prompt_of_the_worker(scene)


@then(parsers.parse("the second prompt of the worker says that the label is longer than {length:d} characters"))
def _says_long_label(scene, length):
    assert f"the label of option 1 is longer than {length} characters" in second_prompt_of_the_worker(scene)


@then("the orchestrator was not started")
def _no_orchestrator(scene):
    assert agent_of(scene).runs("orchestrator", 1) == 0


@given("the settings hold an edge from the worker to the orchestrator when the worker did not pass and is not asking")
def _edge(scene):
    settings_steps._layer(scene, f'[workflows.task.edges."{EDGE}"]\nfrom = "worker"\nto = "orchestrator"\n'
                                 'when = "!passed() && result != \'ask_owner\' && role_answers(\'worker\')"\n')


@then("they are refused, and the problem names that edge")
def _refused(scene):
    assert scene.refused is not None, "the settings were loaded"
    text = str(scene.refused)
    assert EDGE in text and "no question" in text, text
