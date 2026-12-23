"""Steps of `product/task-workflow/role-history.feature`: what a role is told of its round. The rounds are real: the roles of the fake world are scripted
run by run, the engine is stepped to each stop the `Given` names, and the owner answers through the application layer. `scene` comes from conftest."""
from pytest_bdd import given, parsers, then, when

from vataga.engine import application

from tests.product.steps.role_failed_steps import agent_of, script, step_until
from tests.product.steps.workflow_steps import REFERENCE, ctx_of, journal

OPTIONS = [{"id": "yes", "label": "Yes"}, {"id": "no", "label": "No"}]
ORCHESTRATOR_TEXT = "Use main.py"


def ask(question, kind=""):
    return ("ask_owner", {"question": question, "options": OPTIONS, **({"kind": kind} if kind else {})})


def more(scene, role, *runs):
    """The runs of `role` for task 1 after the ones scripted: the engine reads the script run by run, so what is appended is what comes next."""
    verdicts = agent_of(scene).verdicts if scene.ctx is not None else ctx_of(scene).engine.agent.verdicts
    verdicts[(role, 1)] = list(verdicts.get((role, 1), [])) + list(runs)


def entries(scene):
    return journal(ctx_of(scene)).read()


def results(scene, step, result):
    return [entry for entry in entries(scene) if entry.get("step") == step and entry.get("result") == result]


def asked_owner(scene):
    return [item for item in application.list_inbox(ctx_of(scene)) if item["ref"] == REFERENCE and item.get("question")]


def owner_answers(scene, text):
    step_until(scene, REFERENCE, lambda: asked_owner(scene))
    application.answer_choice(scene.ctx, asked_owner(scene)[0]["qid"], None, text)


def worker_asks_the_owner(scene, question, text):
    more(scene, "worker", ask(question, kind="product"))
    owner_answers(scene, text)


@given(parsers.parse('the worker of task 1 asked "{question}" and the owner answered "{text}"'))
def _owner_answered(scene, question, text):
    worker_asks_the_owner(scene, question, text)


@given(parsers.parse('the worker of task 1 asked "{question}" and the owner answered "{text}" in a round that ended'))
def _owner_answered_and_ended(scene, question, text):
    worker_asks_the_owner(scene, question, text)
    application.stop_task(scene.ctx, REFERENCE)
    step_until(scene, REFERENCE, lambda: any("ended" in entry for entry in entries(scene)))
    application.restart_task(scene.ctx, REFERENCE)


@given(parsers.parse('the worker of task 1 asked "{question}" and the owner answered with a text of {length:d} characters'))
def _owner_answered_long(scene, question, length):
    scene.long_answer = ("0123456789" * length)[:length]
    worker_asks_the_owner(scene, question, scene.long_answer)


@given(parsers.parse('the worker handed over its work, the reviewer sent it back and the worker asked "{question}"'))
def _sent_back_and_asked(scene, question):
    more(scene, "worker", ("done", {}), ask(question))
    more(scene, "reviewer", ("no_go", {"findings": ["a finding"]}))
    step_until(scene, REFERENCE, lambda: len(results(scene, "worker", "ask_owner")) == 2)


@given(parsers.parse('the orchestrator answered "{question}"'))
def _orchestrator_answered(scene, question):
    more(scene, "orchestrator", ("answer", {"option": "yes", "text": ORCHESTRATOR_TEXT}))
    step_until(scene, REFERENCE, lambda: results(scene, "orchestrator", "answer"))


@given(parsers.parse('the worker of task 1 handed over its work and the reviewer sent it back with the finding "{finding}"'))
def _sent_back(scene, finding):
    more(scene, "worker", ("done", {}))
    more(scene, "reviewer", ("no_go", {"findings": [finding]}))
    step_until(scene, REFERENCE, lambda: results(scene, "reviewer", "no_go"))


@given(parsers.parse('the worker asked "{question}" and the orchestrator answered it'))
def _asked_and_answered(scene, question):
    more(scene, "worker", ask(question))
    more(scene, "orchestrator", ("answer", {"option": "yes", "text": ORCHESTRATOR_TEXT}))
    step_until(scene, REFERENCE, lambda: results(scene, "orchestrator", "answer"))


def start(scene, role, finish):
    """Step task 1 until `role` is started once more; the run `finish` says is the one after what the `Given` steps scripted."""
    more(scene, role, finish)
    before = agent_of(scene).runs(role, 1)
    step_until(scene, REFERENCE, lambda: agent_of(scene).runs(role, 1) > before)


def prompt_of(scene, role):
    return [prompt for who, subject, prompt in agent_of(scene).prompts if (who, subject) == (role, 1)][-1]


@when("the engine starts the worker of task 1 again")
@when("the engine starts the worker of task 1 in a new round")
def _worker_again(scene):
    start(scene, "worker", ("done", {}))


@when("the engine starts the reviewer of task 1")
def _reviewer(scene):
    more(scene, "worker", ("done", {}))
    start(scene, "reviewer", ("go", {}))


@then(parsers.parse('the prompt of the worker holds the owner\'s answer "{text}"'))
def _worker_owner(scene, text):
    assert text in prompt_of(scene, "worker")


@then(parsers.parse('the prompt of the reviewer holds the owner\'s answer "{text}"'))
def _reviewer_owner(scene, text):
    assert text in prompt_of(scene, "reviewer")


@then(parsers.parse('the prompt of the worker holds the answer of the orchestrator to "{question}"'))
def _worker_orchestrator(scene, question):
    assert ORCHESTRATOR_TEXT in prompt_of(scene, "worker")


@then(parsers.parse('the prompt of the worker holds "{text}" once'))
def _once(scene, text):
    assert prompt_of(scene, "worker").count(text) == 1


@then(parsers.parse('the prompt of the worker does not hold "{text}"'))
def _not_held(scene, text):
    assert text not in prompt_of(scene, "worker")


@then("the prompt of the worker holds the first 1000 characters of the answer")
def _first_thousand(scene):
    prompt = prompt_of(scene, "worker")
    assert scene.long_answer[:1000] in prompt and scene.long_answer[:1001] not in prompt


@then("it names the index of the entry of task 1's journal that holds the whole answer")
def _index(scene):
    index = next(i for i, entry in enumerate(entries(scene)) if entry.get("source") == "owner" and scene.long_answer in str(entry.get("data")))
    assert f"journal entry {index})" in prompt_of(scene, "worker")


@then(parsers.parse('the prompt of the worker holds the finding "{finding}"'))
def _finding(scene, finding):
    assert finding in prompt_of(scene, "worker")
