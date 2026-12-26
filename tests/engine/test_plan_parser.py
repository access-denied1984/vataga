"""Every reader of a plan in the engine asks the parser of the repository (`plan_steps.parser_of`), not the section `## Steps`."""
import pytest

from vataga.engine import plan_steps, run, settings
from vataga.engine.fleet.hub import Hub
from vataga.engine.works_on import WORKS_ON
from vataga.plan.adapters import StepsParser
from vataga.plan.domain import Filed, Plan, Progress, Step
from tests.engine import test_run as base
from tests.engine.test_settings import home  # noqa: F401  (fixture)
from tests.engine.test_task_facts_choice import sized_ctx


class Boxes:
    fields = {}

    def read(self, body, labels, size_labels):
        steps = tuple(Step(n, line[6:], (), ("t.py::a",), "s") for n, line in enumerate(body.splitlines(), 1) if line.startswith("- [ ] "))
        return Filed(Plan(steps, "boxes") if steps else None, {}, () if steps else ("no box",))

    def without_plan(self, body):
        return "without boxes"


@pytest.fixture
def boxes(monkeypatch):
    monkeypatch.setattr(plan_steps, "parser_of", lambda loaded, repository: Boxes())


def ctx_with_boxes(home, tmp_path, body="- [ ] First\n- [ ] Second\n"):
    return sized_ctx(home, tmp_path, body)


def test_the_step_a_run_is_given_and_its_size_come_from_the_parser(boxes, home, tmp_path):
    ctx = ctx_with_boxes(home, tmp_path)
    problems, (plan, progress) = run.planned_step(ctx, "worker", "worker")
    assert problems == () and plan.key == "boxes" and progress.next.goal == "First"
    assert run.task_facts(ctx, "worker", "worker").size == "s"


def test_step_tests_checks_the_step_of_the_parser(boxes, home, tmp_path):
    ctx = ctx_with_boxes(home, tmp_path)
    ctx.round = [{"step": "worker", "result": "step", "role": "worker", "data": {"plan": "boxes", "plan_step": 1}}]
    plan, current = run.step_to_check(ctx)
    assert plan.key == "boxes" and current.goal == "First"


def test_a_run_given_a_step_reads_the_body_as_the_parser_leaves_it(boxes, tmp_path):
    _, _, engine = base.build(tmp_path, base.SCRIPT)
    ctx = run.Ctx(engine, base.TASK, base.journal(tmp_path), [], WORKS_ON["task"].facts(engine, base.TASK, []))
    step = Step(1, "First", (), ("t.py::a",), "s")
    prompt = run.role_prompt(ctx, "worker", "/f", given=(Plan((step,), "boxes"), Progress((), step)))
    assert "without boxes" in prompt and "the body" not in prompt


def test_why_a_plan_cannot_be_read_is_what_the_parser_says(boxes, home, tmp_path):
    ctx = ctx_with_boxes(home, tmp_path, "text")
    assert run.planned_step(ctx, "worker", "worker") == (("no box",), None)


def test_the_hub_counts_the_steps_of_the_parser(boxes, home, tmp_path):
    ctx = ctx_with_boxes(home, tmp_path)
    filed = plan_steps.filed_of(ctx.loaded, ctx.ref.repository, ctx.subject.body, ())
    assert [step and step.goal for step in Hub.possible_steps(filed, ())] == ["First", None]


def test_the_settings_name_the_parser_of_a_repository(home):
    home.machine_layer('[repository_defaults.task_filing]\nparser = "steps"\n')
    loaded = home.load()
    assert loaded.value("repository_defaults.task_filing.parser") == "steps"
    assert isinstance(plan_steps.parser_of(loaded, "o/r"), StepsParser)
    home.repository_layer('[repositories."o/r".task_filing]\nparser = ""\n')
    loaded = home.load()
    assert dict(plan_steps.parser_of(loaded, "o/r").fields) == {}
    assert isinstance(plan_steps.parser_of(loaded, "o/other"), StepsParser)


@pytest.mark.parametrize("table", ["repository_defaults", 'repositories."o/r"'])
def test_settings_that_name_no_parser_are_refused(home, table):
    home.repository_layer(f'[{table}.task_filing]\nparser = "checklst"\n')
    with pytest.raises(settings.SettingsError, match="task_filing.parser .*no parser 'checklst'"):
        home.load()
