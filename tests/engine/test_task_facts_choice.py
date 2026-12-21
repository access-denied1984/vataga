"""Task facts in the model choice: the role step and the tools pick pass the same `TaskFacts` of the same task, and no task passes none."""
from types import SimpleNamespace

from vataga.engine import choice_facts, providers, run, tools
from vataga.engine.ports import Task
from vataga.engine.refs import Ref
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
