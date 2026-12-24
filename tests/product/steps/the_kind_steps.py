"""Steps of `product/inbox/question-kind.feature`: the kind a role marks on its question, and a claim escalated with evidence. `scene` comes from conftest.

The module is named so that it is imported after `size_steps.py`: its step `the worker of task 1 asks "{text}"` would also match the text of the first step here."""
from pytest_bdd import given, parsers, then

from vataga.engine import application

from tests.product.steps import question_steps
from tests.product.steps.role_failed_steps import agent_of, script
from tests.product.steps.workflow_steps import ctx_of, journal

EVIDENCE_TAIL = "no module named app"


@given(parsers.parse('the worker of task 1 asks "{text}" of the kind "{kind}" with the options "{first}" and "{second}"'))
def _asks_of_kind(scene, text, kind, first, second):
    options = [{"id": first, "label": first}, {"id": second, "label": second}]
    asking = ("ask_owner", {"question": text, "kind": kind, "options": options})
    script(scene, "worker", asking, ("done", {})) if ctx_of(scene).answered else script(scene, "worker", asking)
    question_steps.worked(scene)


@given(parsers.parse('the orchestrator escalates with a reason and no evidence in its first run and with the evidence of "{command}" that exited {code:d} in its second'))
def _escalates_with_evidence(scene, command, code):
    evidence = {"command": command, "exit": code, "tail": EVIDENCE_TAIL}
    script(scene, "orchestrator", ("escalate", {"reason": "the interpreter is missing"}), ("escalate", {"reason": "the interpreter is missing", "evidence": evidence}))


@given(parsers.parse('the orchestrator escalates with the reason "{reason}" and no evidence'))
def _escalates_plain(scene, reason):
    script(scene, "orchestrator", ("escalate", {"reason": reason}))


def prompts_of_the_orchestrator(scene):
    return [prompt for role, subject, prompt in agent_of(scene).prompts if (role, subject) == ("orchestrator", 1)]


@then(parsers.re(r'the orchestrator was asked "(?P<text>[^"]+)"'))
def _asked(scene, text):
    assert text in prompts_of_the_orchestrator(scene)[0]


@then(parsers.parse('the prompt of the orchestrator says that the worker claims the kind "{kind}"'))
def _says_claim(scene, kind):
    assert f'marked this question "{kind}": a claim, not a fact' in prompts_of_the_orchestrator(scene)[0]


@then("the second prompt of the orchestrator says that a claim is escalated only with evidence")
def _says_evidence(scene):
    prompts = prompts_of_the_orchestrator(scene)
    assert len(prompts) >= 2 and "a claim is escalated only with evidence" in prompts[1]


@then(parsers.parse('the output shown with it holds the command "{command}" and its exit {code:d}'))
def _output_evidence(scene, command, code):
    output = application.list_inbox(scene.ctx)[0]["output"]
    assert f"{command}: exit {code}" in output and EVIDENCE_TAIL in output


@then(parsers.parse('questions.always_owner is "{first}", "{second}" and "{third}"'))
def _always_owner(scene, first, second, third):
    assert scene.loaded.value("repository_defaults.questions.always_owner") == [first, second, third]


@then(parsers.parse('questions.claims is "{kind}"'))
def _claims(scene, kind):
    assert scene.loaded.value("repository_defaults.questions.claims") == [kind]

