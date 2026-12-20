"""The `{rules}` part of a role's prompt (ADR 0007, decision 4): the worker, the fixer and the reviewer of a task, and
the answering role that answers a question of one. A parent the tracker cannot read makes the step Pending: the role is not started."""
import pytest

from vataga import shipped
from vataga.engine import inputs, run, settings, works_on
from vataga.engine.journal import Journal
from vataga.engine.ports import Pr
from vataga.engine.refs import Ref
from tests.product.world import REPOSITORY, build

RULES = ('[skills]\nadapter = "none"\n'
         '[repositories.demo]\nengine = "new"\ntracker = "github:a/b"\n'
         '[repositories.demo.rules]\npaths = ["product/", "docs/adr/"]\n'
         'task_tag = "@task-{number}"\ntarget_tag = "@target"\nquestion_kind = "product"\n')


def loaded(tmp_path):
    folder = tmp_path / "machine"
    folder.mkdir()
    (folder / "machine.toml").write_text("")
    (folder / "engine.toml").write_text(RULES)
    return settings.load(None, machine_file=folder / "machine.toml", shipped=shipped.DIR)


def ctx_for(engine, kind, number):
    if kind == "task":
        ref = Ref(REPOSITORY, "task", str(number), "")
        journal = Journal(REPOSITORY, str(number), engine.state)
        facts = works_on.WORKS_ON["task"].facts(engine, ref, [])
    else:
        ref = Ref(REPOSITORY, "pr comments", str(number), "pr-")
        journal = Journal(REPOSITORY, ref.name(), engine.state)
        facts = works_on.WORKS_ON["pr"].facts(engine, ref, [])
    return run.Ctx(engine, ref, journal, [], facts)


def test_the_reviewer_of_a_task_pull_request_is_told_its_rules(tmp_path):
    world, engine = build(tmp_path, loaded=loaded(tmp_path))
    world.prs["feat/sp-12/x"] = Pr(40, "open", "head-40", "main", "feat/sp-12/x", "https://pr/40", "PR 40", "me")
    Journal(REPOSITORY, "12", engine.state).append({"started": "worker", "branch": "feat/sp-12/x", "head": "head-12", "source": "engine"})
    prompt = run.role_prompt(ctx_for(engine, "pr", 40), "reviewer", "/f")
    assert "product/" in prompt and "@task-12" in prompt
    assert "loosened" in prompt and "must" in prompt


def test_the_fixer_of_a_pull_request_of_no_task_is_told_nothing(tmp_path):
    world, engine = build(tmp_path, loaded=loaded(tmp_path))
    world.prs["feat/sp-41/x"] = Pr(41, "open", "head-41", "main", "feat/sp-41/x", "https://pr/41", "PR 41", "me")
    prompt = run.role_prompt(ctx_for(engine, "pr", 41), "fixer", "/f")
    assert "product/" not in prompt


def test_the_worker_of_a_part_whose_parent_cannot_be_read_is_not_started(tmp_path):
    """The tracker error makes the step Pending: the role is not started with its own tag only."""
    world, engine = build(tmp_path, loaded=loaded(tmp_path))
    world.states[13] = "open"
    world.parents[13] = 12
    world.unreadable_parents.add(13)
    ref = Ref(REPOSITORY, "task", "13", "")
    journal = Journal(REPOSITORY, "13", engine.state)
    facts = works_on.WORKS_ON["task"].facts(engine, ref, [])
    with pytest.raises(inputs.TrackerUnavailable):
        run.role_prompt(run.Ctx(engine, ref, journal, [], facts), "worker", "/f")
