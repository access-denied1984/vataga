"""Steps of the features of a role that failed or whose worktree changed under it: roles scripted per run in the fake world, the settings read again from
`engine.toml`, a finding entered for its orchestrator, and the scheme of every shipped workflow read as the settings load it. `scene` comes from conftest."""
import pytest
from pytest_bdd import given, parsers, then, when

from vataga.engine import application, cel, findings, inbox, replay, scheme_check, settings
from vataga.engine.scheme_check import answers_questions
from tests.product.steps import settings_steps
from tests.product.steps.workflow_steps import BRANCH, REFERENCE, ctx_of, journal, settings_of, step_until_it_waits
from tests.product.world import REPOSITORY

NO_RESULT = ("failed", {"reason": "the role left no result file"})
INVALID_RESULT = ("failed", {"reason": "the result file is not valid JSON"})
OTHER_WAY = {"option": "other-way", "text": "Take the other way: do nothing by hand."}
ANSWERED = "[repository_defaults.questions]\nanswered_by = \"orchestrator\"\n"
FINDINGS = "[repository_defaults]\nworkflows = [\"task\", \"finding\"]\n"
WORKER_RUNS = 2         # the engine's own wording of "again": the second run of a role


def script(scene, role, *runs, subject=1):
    """The results of the runs of `role` for `subject`, in order; the last one is every later run's."""
    ctx_of(scene).engine.agent.verdicts[(role, subject)] = list(runs)


def agent_of(scene):
    return scene.ctx.engine.agent


def step_until(scene, reference, reached, steps=40):
    for _ in range(steps):
        if reached():
            return
        application.step_task(scene.ctx, reference)
    pytest.fail(f"{reference} did not reach it in {steps} steps")


# ---- the roles and what answers the questions

@given("the orchestrator answers the questions of the repository")
def _answers(scene):
    ctx = ctx_of(scene)
    settings_of(ctx, ANSWERED)
    ctx.answered = True


@given("the worker of task 1 leaves no result in its first run and finishes in its second")
def _worker_second(scene):
    script(scene, "worker", NO_RESULT, ("done", {}))


@given("the worker of task 1 leaves no result in every run")
def _worker_never(scene):
    script(scene, "worker", NO_RESULT)


@given("the reviewer of task 1 leaves an invalid result in its first run and finishes in its second")
def _reviewer_second(scene):
    script(scene, "reviewer", INVALID_RESULT, ("go", {}))


@given(parsers.parse('the orchestrator leaves no result in its first run and answers "{option}" in its second'))
def _orchestrator_second(scene, option):
    assert option == OTHER_WAY["option"]
    script(scene, "orchestrator", NO_RESULT, ("answer", OTHER_WAY))


@given("the orchestrator leaves no result in every run")
def _orchestrator_never(scene):
    script(scene, "orchestrator", NO_RESULT)
    script(scene, "orchestrator", NO_RESULT, subject="finding")


@given("a finding of task 1 waits for the orchestrator")
def _finding(scene):
    ctx = ctx_of(scene)
    settings_of(ctx, FINDINGS)
    found = findings.make("vataga/engine/run.py:120", "the retry loop never stops", "the counter is reset on every pass")
    scene.finding, _ = findings.enter(ctx.engine, found, task=1)


@given("the branch of task 1 gets a new commit while its reviewer runs")
def _moves(scene):
    ctx_of(scene).engine.agent.effects[("reviewer", 1, 0)] = lambda world: world.local.__setitem__(BRANCH, "local-2")


# ---- stepping

@when("the engine steps task 1 until the worker is started again")
def _until_worker_again(scene, monkeypatch):
    if getattr(scene, "run", None) is not None and getattr(scene, "result", None):      # a worker run of the adapter's world, killed
        from tests.product.steps.run_ended_steps import bridge_lost_run
        bridge_lost_run(scene, monkeypatch)
    step_until(scene, REFERENCE, lambda: worker_again(agent_of(scene), getattr(scene, "worker_runs", WORKER_RUNS)))


def worker_again(agent, runs=WORKER_RUNS):
    """The worker has run twice, and when the orchestrator is scripted to answer it, it was started again after the orchestrator ran."""
    if agent.runs("worker", 1) < runs:
        return False
    if ("orchestrator", 1) not in agent.verdicts:
        return True
    order = [role for role, subject, _ in agent.starts if subject == 1 and role in ("worker", "orchestrator")]
    return "orchestrator" in order and order[-1] == "worker"


@when("the engine steps task 1 until the orchestrator is started")
def _until_orchestrator(scene):
    step_until(scene, REFERENCE, lambda: agent_of(scene).runs("orchestrator", 1) >= 1)


@when("the engine steps the finding until it waits")
def _finding_waits(scene):
    step_until_it_waits(scene, scene.finding.text())


# ---- what the run was, and what the owner or the orchestrator was asked

def held(scene, reference=f"{REPOSITORY}#1"):
    return [(item["ref"], item["step"]) for item in application.list_inbox(scene.ctx) if item["ref"] == reference]


@then("the inbox holds no question of task 1 but the owner's yes on merge")
def _only_the_yes(scene):
    assert held(scene) == [(f"{REPOSITORY}#1", "owner yes on merge")]
    assert [item["question"] for item in application.list_inbox(scene.ctx)] == [None]


@then(parsers.parse('the inbox holds the question "{text}" of the finding'))
def _finding_question(scene, text):
    assert held(scene, scene.finding.text()) == [(scene.finding.text(), text)]


@then(parsers.parse('the orchestrator was started for the finding {count:d} times'))
def _finding_runs(scene, count):
    assert agent_of(scene).runs("orchestrator", "finding") == count


@then(parsers.parse('the second prompt of the orchestrator holds the question "{text}"'))
def _second_prompt(scene, text):
    prompts = [prompt for role, subject, prompt in agent_of(scene).prompts if (role, subject) == ("orchestrator", 1)]
    assert len(prompts) == 2 and text in prompts[1]


@then(parsers.parse('the worker of task 1 was given the answer "{option}"'))
def _given_the_answer(scene, option):
    answers = [entry for entry in journal(scene.ctx).read() if entry.get("step") == "orchestrator" and entry.get("result") == "answer"]
    assert [entry["data"].get("option", entry["data"]["text"]) for entry in answers] == [option]
    prompts = [prompt for role, subject, prompt in agent_of(scene).prompts if (role, subject) == ("worker", 1)]
    assert len(prompts) == 2 and answers[0]["data"]["text"] in prompts[1]


@then(parsers.parse('the orchestrator was asked "{step}" with the options "{first}" and "{second}"'))
def _asked(scene, step, first, second):
    asked = [entry for entry in journal(scene.ctx).read() if entry.get("started") == "orchestrator" and "handle" in entry]
    assert [entry.get("answers") for entry in asked] == [step]
    assert [option for option in scene.ctx.loaded.scheme(REPOSITORY, "task").nodes[step].options] == [first, second]
    prompt = next(prompt for role, subject, prompt in agent_of(scene).prompts if role == "orchestrator")
    assert step in prompt and first in prompt and second in prompt


@then("the output shown with it says that the orchestrator left no result")
def _output(scene):
    [item] = application.list_inbox(scene.ctx)
    assert "left no result" in item["output"]


# ---- the shipped settings

@when("the shipped settings are loaded")
def _shipped(scene):
    settings_steps._layer(scene, "")
    settings_steps._load(scene)
    assert scene.refused is None, scene.refused


def role_nodes(scene):
    loaded = scene.loaded
    for workflow in loaded.names("workflows"):
        scheme = loaded.scheme(None, workflow)
        for node in (scheme.nodes.values() if scheme else ()):
            if node.kind == "role":
                yield workflow, scheme, node


def _covers(expr, option):
    """Whether a guard names `result == '<option>'` (or `result in [..., '<option>', ...]`)."""
    for e in scheme_check._walk(expr):
        if isinstance(e, cel.Cmp) and isinstance(e.left, cel.Name) and e.left.parts == ("result",):
            if e.op == "==" and isinstance(e.right, cel.Lit) and e.right.value == option:
                return True
            if e.op == "in" and isinstance(e.right, cel.ListLit) and any(isinstance(i, cel.Lit) and i.value == option for i in e.right.items):
                return True
    return False


def _self_route(scheme, node, result):
    """Whether an edge of the node returns to it on `result`, spelled `result == '<x>'` or in a list."""
    for edge in scheme.edges_from(node.id):
        if edge.to != node.id or not edge.return_ or not edge.when:
            continue
        if _covers(scheme_check._parsed(edge.when), result):
            return True
    return False


@then("every role node of every workflow has an edge back to itself for the result failed")
def _failed_edges(scene):
    """Every role node is routed back to itself on `failed`; a read-only role is routed back to itself on `changed` too (a moved head),
    which is the other half of the card's bounded routes. The following step and the scheme check keep the loops bounded."""
    found = list(role_nodes(scene))
    assert found
    live = settings.SettingsLive(scene.loaded, None)
    lacking = []
    for workflow, scheme, node in found:
        if not _self_route(scheme, node, "failed"):
            lacking.append(f"{workflow}: {node.id} (result failed)")
        if not live.writes_code(replay.role_of(node, live)) and not _self_route(scheme, node, "changed"):
            lacking.append(f"{workflow}: {node.id} (result changed)")
    assert not lacking


@then("every such node has a round limit that asks a question, or gives the question it was given to the owner")
def _limits(scene):
    lacking = []
    for workflow, scheme, node in role_nodes(scene):
        if answers_questions(node):     # the question it answers goes to the owner when it fails every round
            if not any(edge.to == "@owner" and not edge.when for edge in scheme.edges_from(node.id)):
                lacking.append(f"{workflow}: {node.id}")
        elif node.on_limit not in scheme.nodes or scheme.nodes[node.on_limit].kind != "ask":
            lacking.append(f"{workflow}: {node.id}")
    assert not lacking
