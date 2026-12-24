"""Steps of `product/task-workflow/answer-schema.feature`: the roles of the fake world whose answers go through the real turn of the Claude
adapter, which holds each to the schema of its run and asks again in the same session. `scene` comes from conftest."""
from pytest_bdd import given, parsers, then, when

from vataga.agents import claude, protocol
from vataga.engine import findings
from vataga.engine.journal import Journal

from tests.product.steps import repair_steps
from tests.product.steps.role_failed_steps import step_until
from tests.product.steps.workflow_steps import REFERENCE, ctx_of, journal, settings_of
from tests.product.world import REPOSITORY

ORCHESTRATOR_ANSWERS = "[repository_defaults.questions]\nanswered_by = \"orchestrator\"\n"
NOTICED = {"location": "a.py:1", "seen": "the loop never stops", "why": "it hangs"}


def in_one_run(monkeypatch, spec, answers):
    """`(outcome, prompts)` of the adapter's run of `spec` over a client that gives `answers`, one per turn."""
    left, prompts = list(answers), []

    class Client(claude._Session):
        def start(self): pass
        def initialize(self): self.id = "s"
        def account(self, result): pass
        def close(self): pass

        def turn(self, prompt):
            prompts.append(prompt)
            return {"subtype": "success", "structured_output": left.pop(0)}

    monkeypatch.setattr(claude, "_Session", Client)
    return claude.run(spec.folder, spec, {}), prompts


def answering(scene, monkeypatch, role, *answers):
    """The runs of `role` give `answers` turn by turn inside one run; every other role is the fake world's."""
    agent = ctx_of(scene).engine.agent
    start = agent.start
    scene.specs, scene.asked = [], []

    def held(spec, handle=None):
        start(spec, handle)
        if spec.role != role:
            return
        scene.specs.append(spec)
        outcome, prompts = in_one_run(monkeypatch, spec, answers)
        scene.asked += prompts[1:]
        agent.done[handle] = {key: value for key, value in outcome.items() if key != "usage"}

    agent.start = held


def results(scene, step):
    return [entry for entry in journal(scene.ctx).read() if entry.get("step") == step and "result" in entry]


def to_the_round_limit(scene):
    settings_of(ctx_of(scene), ORCHESTRATOR_ANSWERS)
    ctx_of(scene).engine.agent.verdicts[("reviewer", 1)] = ("no_go", {})


@given("the orchestrator answers the round limit of task 1 one level too deep and then in the right form")
def _too_deep(scene, monkeypatch):
    to_the_round_limit(scene)
    right = {"option": "accept", "reason": "the findings are nits"}
    answering(scene, monkeypatch, "orchestrator", {"verdict": "answer", "data": {"data": right}}, {"verdict": "answer", "data": right})


@then(parsers.parse("the orchestrator of task 1 was run {times:d} time"))
def _run_once(scene, times):
    assert scene.ctx.engine.agent.runs("orchestrator", 1) == times
    assert len(scene.asked) == 1 and "'data' was unexpected" in scene.asked[0]


@then("its answer reached the task")
def _reached(scene):
    assert [(entry["result"], entry["data"]["option"]) for entry in results(scene, "orchestrator")] == [("answer", "accept")]


@given(parsers.parse('the round limit of task 1 offers "{first}" and "{second}"'))
def _offers(scene, monkeypatch, first, second):
    to_the_round_limit(scene)
    scene.offered = (first, second)
    scene.monkeypatch = monkeypatch


@when(parsers.parse('the orchestrator answers "{option}"'))
def _answers(scene, option):
    if getattr(scene, "update", None) is not None:      # a run of the fake world that goes on: `step-failed.feature`
        return repair_steps.orchestrator_answers(scene, option)
    right = {"verdict": "answer", "data": {"option": scene.offered[0], "reason": "r"}}
    answering(scene, scene.monkeypatch, "orchestrator", {"verdict": "answer", "data": {"option": option, "reason": "r"}}, right)
    step_until(scene, REFERENCE, lambda: bool(results(scene, "orchestrator")), steps=80)


@then(parsers.parse('it is told in the same run that the options are "{first}" and "{second}"'))
def _told_options(scene, first, second):
    assert len(scene.specs) == 1 and len(scene.asked) == 1
    assert f"'{first}'" in scene.asked[0] and f"'{second}'" in scene.asked[0]


@given("the worker of task 1 is done and names one thing it noticed")
def _noticed(scene, monkeypatch):
    answering(scene, monkeypatch, "worker", {"verdict": "done", "data": {"summary": "done", "noticed": [NOTICED]}})


@then("a finding is entered for it")
def _entered(scene):
    found = findings.make(NOTICED["location"], NOTICED["seen"], NOTICED["why"])
    ref, new = findings.enter(scene.ctx.engine, found, task=1)
    assert not new and Journal(REPOSITORY, ref.name(), scene.ctx.engine.state).read()
    assert scene.asked == []


@given(parsers.parse('the settings of the repository add the field "{name}" to the answer of the reviewer'))
def _adds_field(scene, monkeypatch, name):
    settings_of(ctx_of(scene), f'[roles.reviewer.result_schema.go]\nproperties.{name} = {{type = "string"}}\n')
    answering(scene, monkeypatch, "reviewer", {"verdict": "go", "data": {name: "low"}})


@when("the reviewer of task 1 is started")
def _reviewer_started(scene):
    step_until(scene, REFERENCE, lambda: bool(results(scene, "reviewer")))


@then(parsers.parse('it is told of the field "{name}"'))
def _told_field(scene, name):
    assert f'"{name}"' in scene.specs[0].prompt


@then("an answer that holds it is taken")
def _taken(scene):
    assert [(entry["result"], entry["data"]["risk"]) for entry in results(scene, "reviewer")] == [("go", "low")]
    assert scene.asked == [] and protocol.validate(scene.specs[0], {"verdict": "go", "data": {"risk": "low"}}) == []
