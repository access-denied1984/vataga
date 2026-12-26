"""Task facts in the model choice: the role step and the tools pick pass the same `TaskFacts` of the same task, and no task passes none."""
from types import SimpleNamespace

import pytest

from vataga.engine import choice_facts, providers, run, tools
from vataga.engine.ports import Task
from vataga.engine.refs import Ref
from vataga.plan.domain import plan_of
from tests.engine.test_settings import home  # noqa: F401  (fixture)
from tests.engine import test_tools_choice as base_tools
from tests.engine.test_tools_choice import open_readers, skills_listed  # noqa: F401  (fixture)

MACHINE = ('[roles.qa]\nmodels = ["claude:sonnet", "codex:terra"]\n'
           '[model_rules.small]\nwhen = "\'small\' in labels && repository == \'owner/app\'"\naction = "prepend"\nmodels = ["codex:terra"]\nroles = ["qa"]\n'
           '[repositories."owner/app"]\nmode = "always"\n')


class Engine(base_tools.Engine):
    def __init__(self, tmp_path, loaded):
        self.loaded = loaded
        super().__init__(tmp_path, lambda kwargs: providers.choose("qa", loaded, 100.0, readers=open_readers(), **kwargs))


def ctx_of(loaded, engine, subject, entries=()):
    ctx = base_tools.ctx_of(loaded, engine)
    ctx.subject, ctx.ref, ctx.entries = subject, Ref("owner/app", "task", "7"), list(entries)
    return ctx


def task(*labels):
    return Task(7, "t", "open", None, labels=tuple(labels))


def test_stand_and_tools_pass_task(home, tmp_path):
    home.machine_layer(MACHINE)
    loaded = home.load()
    engine = Engine(tmp_path, loaded)
    ctx = ctx_of(loaded, engine, task("small"))
    facts = run.task_facts(ctx, 'qa')
    assert facts == choice_facts.TaskFacts("owner/app", ("small",), ())
    assert run.role_ready(ctx, "qa") is None
    by_role = ctx.model
    assert engine.calls[-1]["task"] == facts
    assert by_role == "codex:terra"
    assert tools.pick(engine, "qa", [], 1.0, facts) == "ok"
    assert engine.calls[-1]["task"] == facts
    plain = providers.choose("qa", loaded, 100.0, readers=open_readers(), task=facts)
    assert plain.model == by_role


def test_no_task_passes_no_keyword(home, tmp_path):
    home.machine_layer(MACHINE)
    loaded = home.load()
    engine = Engine(tmp_path, loaded)
    for subject in (None, SimpleNamespace(labels=("small",))):
        ctx = ctx_of(loaded, engine, subject)
        assert run.task_facts(ctx, 'qa') is None
        assert run.role_ready(ctx, "qa") is None
        assert "task" not in engine.calls[-1]
        assert ctx.model == "claude:sonnet"
    tools.pick(engine, "qa", [], 1.0)
    assert "task" not in engine.calls[-1]


def test_no_rule_reading_a_task_passes_no_keyword(home, tmp_path):
    home.machine_layer('[roles.qa]\nmodels = ["claude:sonnet"]\n')
    loaded = home.load()
    engine = Engine(tmp_path, loaded)
    ctx = ctx_of(loaded, engine, task("small"))
    assert run.task_facts(ctx, "qa") is None
    assert run.role_ready(ctx, "qa") is None
    assert "task" not in engine.calls[-1]


def test_order_rule_by_task_fact_passes_task(home, tmp_path):
    home.machine_layer('[roles.qa]\nmodels = ["claude:sonnet", "codex:terra"]\n'
                       '[model_rules.fewer]\naction = "order"\nby = "failures"\nroles = ["qa"]\n')
    loaded = home.load()
    ctx = ctx_of(loaded, Engine(tmp_path, loaded), task())
    assert run.task_facts(ctx, "qa") == choice_facts.TaskFacts("owner/app", (), ())


SIZED = ('[model_rules.big]\nwhen = "size != \'s\'"\naction = "remove"\nmodels = ["claude:sonnet"]\n')
PLAN = "A card.\n\n## Steps\n1. One\n   Green: t.py::test_1\n   Size: l\n2. Two\n   Green: t.py::test_2\n   Size: s\n3. Three\n   Green: t.py::test_3\n"


def sized_ctx(home, tmp_path, body, labels=("size/m",), done=(), via=None):
    home.machine_layer(SIZED + '[repository_defaults.task_filing]\nparser = "steps"\n')
    loaded = home.load()
    ctx = ctx_of(loaded, Engine(tmp_path, loaded), Task(7, "t", "open", None, body=body, labels=labels))
    plan = plan_of(body)[0]
    ctx.entries = [{"result": "passed", "data": {"plan": plan.key, "plan_step": n, "commit": f"c{n}"}} for n in done]
    ctx.branch, ctx.via, ctx.answers = "b", via, None
    ctx.git = SimpleNamespace(commit=lambda branch: "head", contains=lambda ancestor, head, fetch: True)
    ctx.flow = SimpleNamespace(reruns=lambda step, result: True)
    return ctx


@pytest.mark.parametrize("done, size", [((), "l"), ((1,), "s"), ((1, 2), "m"), ((1, 2, 3), "m")])
def test_size_is_that_of_the_step_the_worker_is_given(home, tmp_path, done, size):
    ctx = sized_ctx(home, tmp_path, PLAN, done=done)         # step 3 has no size, and no step is left after it: the label says
    assert run.task_facts(ctx, "worker", "worker").size == size


@pytest.mark.parametrize("body, labels, size", [("body", ("size/l",), "l"), ("body", ("other",), ""), (PLAN.replace("Green", "No"), (), "")])
def test_size_without_a_readable_plan_is_the_label_or_empty(home, tmp_path, body, labels, size):
    home.machine_layer(SIZED)
    loaded = home.load()
    ctx = ctx_of(loaded, Engine(tmp_path, loaded), Task(7, "t", "open", None, body=body, labels=labels))
    ctx.branch, ctx.via, ctx.answers, ctx.flow = "b", None, None, SimpleNamespace(reruns=lambda step, result: True)
    ctx.git = SimpleNamespace(commit=lambda branch: None, contains=lambda *_: False)
    assert run.task_facts(ctx, "worker", "worker").size == size


def test_a_run_given_no_step_has_the_size_of_the_task(home, tmp_path):
    ctx = sized_ctx(home, tmp_path, PLAN, via="answer")
    assert run.task_facts(ctx, "worker", "worker").size == "m"


def test_another_role_is_given_no_step_and_no_size(home, tmp_path):
    ctx = sized_ctx(home, tmp_path, PLAN)
    assert run.task_facts(ctx, "qa", "qa").size == ""
