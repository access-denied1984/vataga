"""`run.words_held`: what of a run's answer and commit messages holds a forbidden word; and the shipped edges that send it back."""
from types import SimpleNamespace

import pytest

from vataga import shipped
from vataga.engine import plan_steps, run, settings
from tests.engine import test_run as base


def context(tmp_path, monkeypatch, messages, public=True, edge=True):
    listed = tmp_path / "deny_terms.txt"
    listed.write_text("acme\n")
    monkeypatch.setenv("VATAGA_DENY_TERMS", str(listed))
    git = SimpleNamespace(outgoing=lambda folder, remote: ["feat/acme-branch", *messages])
    return SimpleNamespace(loaded=SimpleNamespace(value=lambda path, default=None: public), engine=SimpleNamespace(repository="r"), git=git, branch="b",
                           flow=SimpleNamespace(reruns=lambda step, result: edge))


def test_the_commit_messages_of_a_role_that_writes_code_are_checked(tmp_path, monkeypatch):
    ctx = context(tmp_path, monkeypatch, ["add the Acme client"])
    info = {"folder": str(tmp_path), "remote": "h"}
    assert run.words_held(ctx, "worker", info, {"summary": "ok"}, writes=True) == [{"place": "the message of commit 1 to push, newest first", "term": 0}]
    assert run.words_held(ctx, "worker", info, {"summary": "ok"}, writes=False) == []      # the branch's name is no role's to mend


@pytest.mark.parametrize("changes", [{"public": False}, {"edge": False}])
def test_nothing_is_given_back_in_a_private_repository_or_without_an_edge(tmp_path, monkeypatch, changes):
    ctx = context(tmp_path, monkeypatch, [], **changes)
    assert run.words_held(ctx, "worker", {"folder": str(tmp_path)}, {"summary": "acme"}, writes=False) == []


def test_a_run_of_an_excursion_is_left_to_the_check_of_the_push(tmp_path, monkeypatch):
    ctx = context(tmp_path, monkeypatch, [])
    assert run.words_held(ctx, "worker", {"folder": str(tmp_path), "via": "conflict"}, {"summary": "acme"}, writes=False) == []


def role_nodes():
    loaded = settings.load(None, machine_file=base.no_skills_machine(), shipped=shipped.DIR)
    for name in loaded.names("workflows"):
        scheme = loaded.scheme(None, name)
        for node in scheme.nodes.values():
            if node.kind == "role":
                yield scheme, node


def test_every_role_of_a_shipped_workflow_gets_its_answer_back_twice():
    missing = []
    for scheme, node in role_nodes():
        back = [e for e in scheme.edges if e.from_ == node.id and e.to == node.id and "'forbidden word'" in e.when]
        if not back or f"words_in_row('{node.id}') < 3" not in back[0].when or back[0].counts:
            missing.append((scheme.name, node.id))
    assert not missing


# ---- a planned step that is run again for its words

def step_run(result, **data):
    start = {"started": "worker", "role": "worker", "plan": "p", "plan_step": 1, "uncounted": True, "handle": "h"}
    return [start, {"step": "worker", "role": "worker", "result": result, "uncounted": True, "data": data}]


def test_the_run_after_a_forbidden_word_is_no_new_try_of_the_step():
    entries = step_run("forbidden word") + step_run("step")
    assert plan_steps.tries(entries, "p", 1) == 1 and plan_steps.uncounted_visits(entries) == 1


@pytest.mark.parametrize("entries, committed", [(step_run("forbidden word", committed=True), True), (step_run("forbidden word", committed=False), False),
                                                (step_run("failed", committed=True), False), ([], False)])
def test_a_step_given_back_after_its_commit_needs_no_new_one(entries, committed):
    assert run.committed_before(SimpleNamespace(entries=entries), "worker") is committed
