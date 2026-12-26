"""`why_from` of an ask node (`run.shown`): its question shows the reasons under its text."""
from types import SimpleNamespace

import pytest

from vataga import shipped
from vataga.engine import run, scheme_check, settings
from vataga.engine.scheme import parse
from vataga.engine.scheme_flow import SchemeFlow

REASONS = ("the task has no plan", "the task has no size label, or more than one")
LISTED = "- the task has no plan\n- the task has no size label, or more than one"


def scheme(why_from):
    return parse("task", {"start": "ask", "nodes": {"ask": {"kind": "ask", "text": "Broken.", "why_from": why_from, "options": ["stop"]},
                                                   "done": {"kind": "end", "reason": "done"}},
                          "edges": {"stop": {"from": "ask", "to": "done"}}})


def context(why_from, value):
    return SimpleNamespace(flow=SchemeFlow(scheme(why_from), None, False), facts=SimpleNamespace(**{why_from: value}))


@pytest.mark.parametrize("why_from, value, reason, shows", [
    ("filing_problems", REASONS, "", LISTED),
    ("filing_problems", REASONS, "I cannot tell.", LISTED + "\n\nI cannot tell."),
    ("title", "A list", "", "- A list"),
], ids=["a list", "with the answering role's reason", "a text"])
def test_the_question_shows_each_reason(why_from, value, reason, shows):
    assert run.shown(context(why_from, value), "ask", reason) == {"shows": shows}


def test_no_reasons_show_nothing():
    assert run.shown(context("filing_problems", ()), "ask") == {}


@pytest.mark.parametrize("now, shows", [((), None), (REASONS[:1], "- the task has no plan")], ids=["none left", "one left"])
def test_an_open_question_shows_the_reasons_as_they_are_now(now, shows):
    entries = []
    ctx = context("filing_problems", REASONS)
    ctx.facts.head = ctx.facts.commit = "abc"
    ctx.begun, ctx.branch, ctx.round, ctx.token, ctx.engine = lambda: True, "", 0, "", None
    ctx.entries, ctx.journal = entries, SimpleNamespace(append=entries.append)
    ctx.flow.per_facts = lambda: ()
    run.ask_run(ctx, "ask")
    run.ask_run(ctx, "ask")
    assert len(entries) == 1        # nothing changed: asked once
    ctx.facts.filing_problems = now
    run.ask_run(ctx, "ask")
    assert (len(entries), entries[-1].get("shows")) == (2, shows)


def problems_of(why_from):
    loaded = settings.load(None, machine_text="", shipped=shipped.DIR)
    found = scheme_check.check_semantic(scheme(why_from), settings.SettingsLive(loaded, None), None)
    return [problem.message for problem in found if problem.key == "why_from"]


@pytest.mark.parametrize("why_from", ["nothing", "filing_kept"])
def test_a_why_from_that_names_no_text_is_refused_with_the_settings(why_from):
    assert problems_of(why_from) == [f"{why_from!r} is no fact of a text or a list of texts"]


def test_a_why_from_that_names_a_list_of_texts_is_taken_and_its_fact_is_read():
    assert problems_of("filing_problems") == []
    assert SchemeFlow(scheme("filing_problems"), None, False).reads("filing_problems")
