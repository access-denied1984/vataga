"""Steps of the task-size features: what the worker may finish with, what a `split` it answers anyway does, and where a remainder goes.
The daemon over the fake world is made once, when the first `When` needs it: the `Given` steps only gather its settings and the scripts of its roles."""
import pytest
from pytest_bdd import given, parsers, then, when

from vataga.engine import application, run
from vataga.engine.decisions import Ask, End
from vataga.engine.journal import Journal
from vataga.engine.refs import Ref
from tests.product.steps.workflow_steps import REFERENCE, plan, running
from tests.product.world import LOADED, REPOSITORY, go

REMAINDER_PREFIX = "remainder-"


@given("task 1 is taken")
def _taken(scene):
    plan(scene)


@given("cards are filed without asking")
def _no_confirm(scene):
    plan(scene)["extra"] += '[repository_defaults.cards]\nconfirm = "none"\n'


@given("the orchestrator answers the questions of task 1")
def _orchestrator_answers(scene):
    plan(scene)["extra"] += f'[repositories.{REPOSITORY}.questions]\nanswered_by = "orchestrator"\n'


@given("the repository asks every task for a plan")
def _asks_for_plan(scene):
    plan(scene)["extra"] += (f'[repositories.{REPOSITORY}.task_filing]\nparser = "steps"\n'
                             f'[repositories.{REPOSITORY}.task_filing.contract."a plan"]\nholds = "steps > 0"\nsays = "the task has no plan"\n')


@given(parsers.parse('the worker of task 1 answers "{verdict}" with two parts'))
def _worker_answers(scene, verdict):
    parts = [{"title": "Parse the file", "body": "Read it.", "result": "a file gives records"},
             {"title": "Show the records", "body": "List them.", "result": "the list shows every record"}]
    plan(scene)["verdicts"][("worker", 1)] = (verdict, {"summary": "two mechanisms", "tasks": parts})


@given(parsers.parse('the worker of task 1 asks "{text}"'))
def _worker_asks(scene, text):
    options = [{"id": "part-now", "label": "You pick the part to do now", "recommended": True}, {"id": "whole", "label": "You keep the task whole"}]
    plan(scene)["verdicts"][("worker", 1)] = [("ask_owner", {"question": text, "options": options}), ("done", {})]


@given(parsers.parse('the orchestrator answers with the remainder "{text}"'))
def _orchestrator_remainder(scene, text):
    answer = {"option": "part-now", "reason": "the card names one mechanism", "text": "Do the first mechanism only.", "remainder": text}
    gathered = plan(scene)["verdicts"]
    gathered[("orchestrator", 1)] = ("answer", answer)
    gathered[("splitter", None)] = ("remainder", {"tasks": [{"title": text, "body": "Show them.", "result": f"{text}."}]})


@given("task 1 has a plan of one step")
def _has_plan(scene):
    running(scene).world.task_bodies[1] = "Show the export.\n\n## Steps\n1. The file is parsed\n   Green: tests/test_file.py::test_parsed\n"


@when("the engine starts the worker of task 1")
def _start_worker(scene):
    go(running(scene).engine, 1, "worker")


@when(parsers.parse('the shipped workflow "{name}" is read'))
def _read(scene, name):
    scene.scheme = LOADED.scheme(REPOSITORY, name)


@then(parsers.parse('the worker of task 1 is told to finish with "{first}" or "{second}"'))
def _told(scene, first, second):
    prompt = scene.ctx.engine.agent.prompt
    assert f"<one of: {first}, {second}>" in prompt and "split" not in prompt


@then("no task is filed for task 1")
def _nothing_filed(scene):
    assert scene.ctx.world.created == [] and scene.ctx.world.filed == {}


@then("the owner is asked about the worker of task 1")
def _owner_asked(scene):
    items = application.list_inbox(scene.ctx)
    assert [item["ref"] for item in items] == [REFERENCE] and items[0]["step"].partition(":")[0] == "worker"


@then("no edge of it leads from the worker to the splitter")
def _no_edge(scene):
    assert not [edge for edge in scene.scheme.edges if edge.from_ == "worker" and edge.to == "splitter"] and "splitter" not in scene.scheme.nodes


@then(parsers.parse('it has no step "{name}"'))
def _no_step(scene, name):
    assert name not in scene.scheme.nodes


@then(parsers.parse('the splitter is told "{problem}", and nothing is filed for the remainder'))
def _splitter_told(scene, problem):
    engine = scene.ctx.engine
    [name] = [name for repository, name in Journal.all(engine.state) if repository == REPOSITORY and name.startswith(REMAINDER_PREFIX)]
    for _ in range(40):
        if isinstance(run.step(engine, Ref(REPOSITORY, "remainder", name, "")).decision, (End, Ask)):
            break
    told = [prompt for handle, prompt in engine.agent.prompts_by_handle.items() if ("splitter", None, handle) in engine.agent.starts]
    assert len(told) > 1 and problem in told[1]
    assert scene.ctx.world.filed == {}


@then(parsers.parse('a task is filed for the remainder "{text}" by "{action}"'))
def _filed(scene, text, action):
    engine = scene.ctx.engine
    names = [name for repository, name in Journal.all(engine.state) if repository == REPOSITORY and name.startswith(REMAINDER_PREFIX)]
    assert len(names) == 1
    ref = Ref(REPOSITORY, "remainder", names[0], "")
    for _ in range(40):
        if isinstance(run.step(engine, ref).decision, (End, Ask)):
            break
    else:
        pytest.fail("the remainder did not settle in 40 steps")
    assert [title for title, body in scene.ctx.world.filed.values()] == [text]
    assert action in [entry.get("step") for entry in Journal(REPOSITORY, names[0], engine.state).read() if entry.get("result") == "ok"]


@then("the worker of task 1 is run again with the answer")
def _run_again(scene):
    agent = scene.ctx.engine.agent
    starts = [start for start in agent.starts if start[:2] == ("worker", 1)]
    assert len(starts) == 2 and "Do the first mechanism only." in agent.prompts_by_handle[starts[-1][2]]
