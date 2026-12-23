"""The `per` kinds `change` and `own_commit` and the journal fact `stands` (ADR 0018): a clean merge of the base made by the engine alters neither."""
from types import SimpleNamespace

from vataga.engine import fact_registry, interpret, per
from vataga.engine.decisions import End
from vataga.engine.replay import replay
from vataga.engine.scheme import parse

OWN, BASE1, BASE2, MERGE1, MERGE2, FORK = "own", "base1", "base2", "merge1", "merge2", "fork"


def facts(head, fork, commit=None):
    return SimpleNamespace(head=head, fork=fork, commit=commit or head)


def clean(commit, clean_of, base_commit, fork):
    """The entry of a `merge base` that made a clean merge."""
    return {"step": "merge base", "result": "ok", "source": "engine", "data": {"commit": commit, "clean_of": clean_of, "base_commit": base_commit, "fork": fork}}


FIRST = clean(MERGE1, OWN, BASE1, FORK)
SECOND = clean(MERGE2, MERGE1, BASE2, BASE1)


def test_change_is_the_fork_and_the_head():
    assert per.PER["change"](facts(OWN, FORK), []) == f"{FORK}..{OWN}"


def test_a_clean_merge_of_the_base_leaves_the_change_as_it_was():
    assert per.PER["change"](facts(MERGE1, BASE1), [FIRST]) == f"{FORK}..{OWN}"


def test_two_clean_merges_are_stepped_back_over_one_after_the_other():
    assert per.PER["change"](facts(MERGE2, BASE2), [FIRST, SECOND]) == f"{FORK}..{OWN}"


def test_a_merge_that_is_not_in_the_journal_is_a_new_change():
    assert per.PER["change"](facts(MERGE1, BASE1), []) == f"{BASE1}..{MERGE1}"


def test_a_merge_of_another_base_than_the_fork_is_a_new_change():
    assert per.PER["change"](facts(MERGE1, "other"), [FIRST]) == f"other..{MERGE1}"


def test_a_merge_the_role_wrote_is_no_clean_merge():
    entry = {**FIRST, "source": "worker"}
    assert per.PER["change"](facts(MERGE1, BASE1), [entry]) == f"{BASE1}..{MERGE1}"


def test_a_head_the_base_holds_keeps_the_change_recorded_last():
    entries = [{"step": "reviewer", "result": "go", "per": {"change": f"{FORK}..{OWN}"}}]
    assert per.PER["change"](facts(OWN, OWN), entries) == f"{FORK}..{OWN}"


def test_a_head_that_is_unknown_still_differs_from_a_known_one():
    assert per.PER["change"](facts("x", None), []) != f"{FORK}..{OWN}"


def test_own_commit_steps_back_over_the_clean_merges_on_top():
    assert per.PER["own_commit"](facts(MERGE2, BASE2), [FIRST, SECOND]) == OWN
    assert per.PER["own_commit"](facts(MERGE2, BASE2, OWN), [FIRST]) == OWN
    assert per.PER["own_commit"](facts(MERGE2, BASE2, "later"), [FIRST]) == "later"


def test_own_commit_is_recorded_at_the_end_of_the_step():
    assert per.PER["own_commit"].at_end and not per.PER["change"].at_end


def test_the_facts_are_registered_with_their_per_kinds():
    assert fact_registry.fact("change").per is not None and fact_registry.fact("own_commit").per is not None
    assert fact_registry.fact("fork").nullable and fact_registry.fact("stands") is not None


SCHEME = parse("task", {"start": "merge base", "nodes": {
    "merge base": {"kind": "action", "do": "merge base", "passes": ["ok"], "next": "gate"},
    "gate": {"kind": "xor", "next": "ask"},
    "ask": {"kind": "ask", "options": ["yes", "no"], "passes": ["yes"], "per": ["change"], "next": "end"},
    "end": {"kind": "end"}}, "edges": {"gate: stands": {"from": "gate", "to": "end", "when": "stands('ask')"}}})


class Live:
    def passes(self, role): return frozenset()
    def setting(self, key): return None


def stands(entries, now):
    return fact_registry.fact("stands").read(replay(SCHEME, entries, Live()), "ask", facts=now)


YES = {"step": "ask", "result": "yes", "source": "owner", "per": {"change": f"{FORK}..{OWN}"}}


def test_a_yes_stands_while_the_change_is_the_one_it_was_given_for():
    assert stands([YES], facts(OWN, FORK))
    assert stands([YES, FIRST], facts(MERGE1, BASE1))


def test_a_yes_stands_after_the_path_was_cut_back_past_it():
    entries = [{"step": "merge base", "result": "ok", "source": "engine"}, YES, FIRST]
    assert stands(entries, facts(MERGE1, BASE1)) and not replay(SCHEME, entries, Live()).on_path("ask")


def test_a_yes_does_not_stand_for_another_change():
    assert not stands([YES], facts("new", FORK))


def test_an_answer_that_is_no_yes_does_not_stand_and_neither_does_none():
    assert not stands([{**YES, "result": "no"}], facts(OWN, FORK))
    assert not stands([], facts(OWN, FORK))


def test_the_gate_skips_the_ask_while_the_yes_stands():
    assert isinstance(interpret.decide(SCHEME, facts(MERGE1, BASE1), [YES, FIRST], Live())[0], End)
    assert not isinstance(interpret.decide(SCHEME, facts("new", FORK), [YES, FIRST], Live())[0], End)


def test_the_review_of_the_pull_request_text_is_found_by_the_change_not_the_head():
    from vataga.engine import pr_body
    task = SimpleNamespace(url="https://t/7", title="t")
    flow = SimpleNamespace(tags=lambda node: frozenset({"pr_review"}) if node == "reviewer" else frozenset())
    review = {"step": "reviewer", "result": "go", "head": OWN, "per": {"change": f"{FORK}..{OWN}"}}
    other = {"step": "reviewer", "result": "no_go", "head": "x", "per": {"change": "a..b"}}
    render = lambda head, change: pr_body.render("{review}", [review, other], head, task, "", 20, "/w", "/h", flow, change)
    assert render(MERGE1, f"{FORK}..{OWN}") == "go\n"      # the head is a clean merge on top of the reviewed one
    assert render(MERGE1, "other..x") == "none\n"
    assert render(OWN, None) == "go\n"                  # a workflow that does not read `change`: the head as before
    assert render(MERGE1, None) == "none\n"
