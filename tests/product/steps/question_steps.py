"""Steps of `product/inbox/question-answer.feature`: the question a role asks, and who may be sent a result. `scene` comes from conftest."""
from dataclasses import replace

from pytest_bdd import given, parsers, then, when

from vataga.engine import application, run

from tests.product.steps import settings_steps
from tests.product.steps.role_failed_steps import REFERENCE, _answers, agent_of, script, step_until
from tests.product.steps.workflow_steps import BRANCH, ctx_of, journal, reviews

EDGE = "worker: failed orchestrator"
WHO = "who?"


def asking(*ids, label=None):
    return ("ask_owner", {"question": WHO, **({"options": [{"id": i, "label": label or i} for i in ids]} if ids else {})})


RUNS = 6


def worked(scene, runs=RUNS):
    """The worker commits in every run before it asks: a question of a worker that did no work is no progress, not a question held to its shape."""
    for run in range(runs):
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
                                 'when = "!passed() && result != \'ask_owner\' && role_answers(\'worker\') && visits(\'orchestrator\') < 12"\n')


@then("they are refused, and the problem names that edge")
def _refused(scene):
    assert scene.refused is not None, "the settings were loaded"
    text = str(scene.refused)
    assert EDGE in text and "no question" in text, text


UNLIMITED = "worker: round limit: orchestrator"


@given("the settings hold an edge from an ask to the orchestrator that reads no visits")
def _unlimited_edge(scene):
    settings_steps._layer(scene, f'[workflows.task.edges."{UNLIMITED}"]\nwhen = "role_answers(\'worker: round limit\')"\n')


@then('they are refused, and the problem names that edge and "visits"')
def _refused_unlimited(scene):
    assert scene.refused is not None, "the settings were loaded"
    text = " ".join(map(str, [scene.refused, *scene.refused.others]))
    assert f"workflows.task.edges.{UNLIMITED}" in text and "visits" in text, text


# ---- the answering role: what it is given, and what it answers

BY_HAND, OTHER_WAY = "by-hand", "other-way"
TEXT = "Take the other way: do nothing by hand."


def answer(option, text=TEXT):
    return ("answer", {"option": option, **({"text": text} if text else {})})


@given(parsers.parse('the orchestrator answers "{first}" in its first run and "{second}" in its second'))
def _two_answers(scene, first, second):
    script(scene, "orchestrator", answer(first), answer(second))


@given(parsers.parse('the orchestrator answers "{option}" in every run'))
def _every_answer(scene, option):
    script(scene, "orchestrator", answer(option))


@given(parsers.parse('the orchestrator answers with the text "{text}" and no option'))
def _text_only(scene, text):
    script(scene, "orchestrator", ("answer", {"text": text}))


@given(parsers.parse('the orchestrator escalates without a reason in its first run and with the reason "{reason}" in its second'))
def _escalates(scene, reason):
    script(scene, "orchestrator", ("escalate", {}), ("escalate", {"reason": reason}))


def orchestrator_prompt(scene):
    return next(prompt for role, subject, prompt in agent_of(scene).prompts if (role, subject) == ("orchestrator", 1))


@then(parsers.parse('the prompt of the orchestrator holds the question "{text}"'))
def _prompt_question(scene, text):
    assert text in orchestrator_prompt(scene)


@then(parsers.parse('it holds the option ids "{first}" and "{second}"'))
def _prompt_ids(scene, first, second):
    prompt = orchestrator_prompt(scene)
    assert f"- {first}:" in prompt and f"- {second}:" in prompt


@then(parsers.parse('the worker of task 1 was given only the answer "{option}"'))
def _only_the_answer(scene, option):
    answers = [entry for entry in journal(scene.ctx).read() if entry.get("step") == "orchestrator" and entry.get("result") == "answer"]
    assert [entry["data"]["option"] for entry in answers] == [option]
    prompts = [prompt for role, subject, prompt in agent_of(scene).prompts if (role, subject) == ("worker", 1)]
    assert len(prompts) == 2 and "zzz" not in prompts[1]


@then(parsers.parse('the second prompt of the orchestrator says that "{option}" is none of the options'))
def _says_none(scene, option):
    prompts = [prompt for role, subject, prompt in agent_of(scene).prompts if (role, subject) == ("orchestrator", 1)]
    assert len(prompts) >= 2 and f'"{option}" is none of the options' in prompts[1]


@then(parsers.parse('the journal of task 1 holds the answer "{option}" to "{step}"'))
def _journal_answer(scene, option, step):
    assert any(entry.get("step") == step and entry.get("result") == option for entry in journal(scene.ctx).read())


@then(parsers.parse('the output shown with it says that "{option}" is none of the options'))
def _output_none(scene, option):
    assert f'"{option}" is none of the options' in application.list_inbox(scene.ctx)[0]["output"]


@then(parsers.parse('the output shown with it holds the reason "{reason}"'))
def _output_reason(scene, reason):
    assert reason in application.list_inbox(scene.ctx)[0]["output"]


@then("the orchestrator was started for the finding")
def _finding_orchestrator(scene):
    assert agent_of(scene).runs("orchestrator", "finding") >= 1


@then("its result was not checked as an answer")
def _not_checked(scene):
    starts = [entry for entry in journal(scene.ctx, scene.finding.name()).read() if entry.get("started") == "orchestrator" and "handle" in entry]
    assert starts and all("check" not in entry for entry in starts)


# ---- an answer that was given is not dropped (`step-failed.feature`)

def numbered(run):
    return f"Answer {run}: take the other way."


@given(parsers.parse("the worker of task 1 asks {count:d} questions and then finishes"))
def _asks_many(scene, count):
    worked(scene, count)
    script(scene, "worker", *[asking(BY_HAND, OTHER_WAY)] * count, ("done", {}))
    script(scene, "orchestrator", *[answer(OTHER_WAY, numbered(run)) for run in range(1, count + 1)])


@then(parsers.parse("the worker of task 1 was given {count:d} answers"))
def _given_answers(scene, count):
    prompts = [prompt for role, subject, prompt in agent_of(scene).prompts if (role, subject) == ("worker", 1)]
    assert [run for run in range(1, count + 1) if not any(numbered(run) in prompt for prompt in prompts[run:])] == []
    assert agent_of(scene).runs("orchestrator", 1) == count


# ---- what the answering role may give is limited before it is asked (`step-failed.feature`)

ENDLESS = 20      # more runs than any limit allows


@given("the orchestrator gives another try in every run")
def _another_try(scene):
    _answers(scene)


@given("the reviewer of task 1 never passes")
def _never_passes(scene):
    script(scene, "reviewer", ("no_go", {}))
    script(scene, "orchestrator", answer("one more round"))


@given("the stand of task 1 never comes up")
def _never_up(scene, monkeypatch):
    failing = replace(run.ACTIONS["stands up"], run=lambda ctx, step: run.Done("failed", {}))
    monkeypatch.setitem(run.ACTIONS, "stands up", failing)
    ctx_of(scene).world.task_labels[1] = ["qa"]        # only such a task is walked, and so takes a stand
    script(scene, "orchestrator", answer("retry"))


@then(parsers.parse("the orchestrator of task 1 was run {times:d} times"))
def _ran_times(scene, times):
    assert agent_of(scene).runs("orchestrator", 1) == times


@given("the worker of task 1 asks a question in every run")
def _asks_without_end(scene):
    worked(scene, ENDLESS)
    script(scene, "worker", asking(BY_HAND, OTHER_WAY))
    script(scene, "orchestrator", *[answer(OTHER_WAY, numbered(run)) for run in range(1, ENDLESS + 1)])


@then("the inbox holds the question of the worker of task 1")
def _holds_the_workers(scene):
    assert [item["question"]["text"] for item in application.list_inbox(scene.ctx)] == [WHO]


def step_until_the_owner_is_asked(scene):
    step_until(scene, REFERENCE, lambda: bool(application.list_inbox(scene.ctx)), steps=80)


@given(parsers.parse("the orchestrator failed {count:d} times on the round limit of the reviewer of task 1"))
def _failed_on_the_limit(scene, count):
    _answers(scene)
    script(scene, "reviewer", ("no_go", {}))
    script(scene, "orchestrator", *[("failed", {"reason": "no answer"})] * count, answer("one more round"))
    step_until_the_owner_is_asked(scene)
    assert agent_of(scene).runs("orchestrator", 1) == count


@given(parsers.parse('the owner answered it with "{option}"'))
def _owner_answered(scene, option):
    [item] = application.list_inbox(scene.ctx)
    scene.starts = agent_of(scene).runs("orchestrator", 1)
    application.answer_option(scene.ctx, item["qid"], option, None)


@when("the reviewer of task 1 comes to its round limit again")
def _limit_again(scene):
    reviewed = len(reviews(scene))
    step_until(scene, REFERENCE, lambda: agent_of(scene).runs("orchestrator", 1) > scene.starts, steps=80)
    assert len(reviews(scene)) > reviewed


@then("the orchestrator is started for it")
def _started_for_it(scene):
    assert agent_of(scene).runs("orchestrator", 1) == scene.starts + 1
