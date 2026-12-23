"""The rules of an ask a failing step leads to: how long its question stands, who is asked, and what `retry` does to the round."""
from dataclasses import replace
from pathlib import Path

import pytest

from vataga import shipped
from vataga.dispatch.domain import failures
from vataga.engine import interpret, replay, scheme_check, settings
from vataga.engine.decisions import Ask, Step
from vataga.engine.settings import SettingsLive
from tests.engine.test_repair_wait import NOW, facts, raised, task
from tests.product.world import LOADED

ASK = "step failed"
ORCHESTRATOR = "orchestrator"


def asking():
    """The shipped task workflow with its interrupt led to an ask the answering role gets first."""
    shipped = task()
    wait = next(one for one in shipped.interrupts if one.id == "step fails")
    node = replace(shipped.nodes["worker: round limit"], id=ASK, options=("retry", "stop"))
    route = next(edge for edge in shipped.edges if edge.id == "worker: round limit: orchestrator")
    stop = next(edge for edge in shipped.edges if edge.from_ == "push: refused" and edge.to == "stop")
    edges = (replace(route, id=f"{ASK}: orchestrator", from_=ASK,
                     when=f"role_answers('{ASK}') && visits('{ASK}') < 2"),
             replace(stop, id=f"{ASK}: stop", from_=ASK, when=""))
    return replace(shipped, nodes={**shipped.nodes, ASK: node}, edges=shipped.edges + edges,
                   interrupts=tuple(replace(one, to=ASK) if one is wait else one for one in shipped.interrupts))


class Live(SettingsLive):
    def setting(self, key):
        return ORCHESTRATOR if key == "questions.answered_by" else super().setting(key)


def decision(entries, age=0):
    [found] = interpret.decide(asking(), facts(age=age), entries, Live(LOADED, "demo"))
    return found


def asked(head=None):
    return {"asked": ASK, "holds": True, "options": ["retry", "stop"], "head": head, "source": "engine"}


STARTED = {"started": ORCHESTRATOR, "handle": "h", "answers": ASK}
FAILED_PUSH = raised(3)


def result(of, verdict, **more):
    return {"step": of, "result": verdict, **more}


def test_the_answering_role_is_asked_first():
    found = decision(FAILED_PUSH)
    assert isinstance(found, Step) and (found.name, found.answers) == (ORCHESTRATOR, ASK)


def test_the_question_stands_when_the_failure_is_an_hour_old():
    found = decision([*FAILED_PUSH, asked()], age=7200)
    assert isinstance(found, Step) and found.answers == ASK


@pytest.mark.parametrize("failure", [
    [{"error": ORCHESTRATOR, "source": "daemon", "engine": "c1", "at": NOW.isoformat()}],
    [STARTED, {"aborted": ORCHESTRATOR, "cause": "lost", "lost": True, "at": NOW.isoformat()}],
    [STARTED, {"aborted": ORCHESTRATOR, "cause": "limit", "at": NOW.isoformat()}],
    [STARTED, {"aborted": ORCHESTRATOR, "at": NOW.isoformat()}],
    [{"error": "facts", "at": NOW.isoformat()}],
    [STARTED, result(ORCHESTRATOR, "failed", answers=ASK)],
], ids=["raised", "lost", "refused by the provider", "refused", "facts", "failed"])
@pytest.mark.parametrize("age", [0, 7200])
def test_a_role_that_failed_leaves_the_question_to_the_owner(failure, age):
    found = decision([*FAILED_PUSH, asked(), *failure], age)
    assert isinstance(found, Ask) and found.step == ASK


@pytest.mark.parametrize("entry", [
    {"error": ORCHESTRATOR, "transient": True},
    {"aborted": ORCHESTRATOR, "spends": False},
    {"aborted": ORCHESTRATOR, "stage": "resume"},
], ids=["transient error", "not launched", "session not resumed"])
def test_a_run_that_is_no_failure_is_started_again(entry):
    found = decision([*FAILED_PUSH, asked(), entry], age=7200)
    assert isinstance(found, Step) and found.name == ORCHESTRATOR


@pytest.mark.parametrize("data, reason", [
    ({"reason": "cannot read the log"}, "cannot read the log"),
    ({}, "the orchestrator left no result"),
])
def test_failed_answering_role_gives_the_owner_its_reason(data, reason):
    found = decision([*FAILED_PUSH, asked(), STARTED, result(ORCHESTRATOR, "failed", answers=ASK, data=data)])
    assert isinstance(found, Ask) and found.reason == reason


def test_an_escalation_is_the_owners():
    found = decision([*FAILED_PUSH, asked(), STARTED, result(ORCHESTRATOR, "escalate", answers=ASK, data={"reason": "r"})])
    assert isinstance(found, Ask) and found.step == ASK


def answered(source):
    by_role = [STARTED, result(ORCHESTRATOR, "answer", answers=ASK)] if source == ORCHESTRATOR else []
    return [result("branch", "ok"), *FAILED_PUSH, asked(), *by_role, result(ASK, "retry", source=source)]


@pytest.mark.parametrize("source, visits", [(ORCHESTRATOR, 1), ("owner", 0)])
def test_retry_puts_the_task_back_where_it_was(source, visits):
    round_ = replay.replay(asking(), answered(source), Live(LOADED, "demo"))
    assert round_.path_nodes() == ["branch"]
    assert round_.visits(ASK) == visits


def test_an_owners_retry_as_an_action_of_the_inbox_does_the_same():
    entries = [result("branch", "ok"), *FAILED_PUSH, asked(), result(ASK, "retry", action="retry", source="owner")]
    round_ = replay.replay(asking(), entries, Live(LOADED, "demo"))
    assert round_.path_nodes() == ["branch"] and round_.visits(ASK) == 0


def test_the_third_time_is_the_owners():
    entries = [*answered(ORCHESTRATOR), *answered(ORCHESTRATOR)[1:], *FAILED_PUSH]
    found = decision(entries)
    assert isinstance(found, Ask) and found.step == ASK


def test_the_check_asks_no_route_of_an_ask_the_interrupt_leads_to():
    assert scheme_check.failure_asks(asking()) == {ASK}
    assert scheme_check.failure_asks(task()) == set()


def documented():
    """The first recipe of "A repository that wants to be asked", as the document gives it."""
    text = (Path(__file__).resolve().parents[2] / "docs" / "engine-settings.md").read_text("utf-8")
    return text.split("### A repository that wants to be asked")[1].split("```toml\n")[1].split("```")[0]


@pytest.mark.parametrize("source, more, count", [("owner", 3, 3), (ORCHESTRATOR, 1, 4)])
def test_a_step_that_still_fails_after_retry_is_asked_again(source, more, count):
    """The owner's `retry` ends the count of failures, the role's does not."""
    entries = [*answered(source), *raised(more)]
    assert failures.in_row(entries, "push", failures.FAILED_CAUSES) == count
    found = decision(entries)
    assert isinstance(found, Step) and found.answers == ASK


def test_the_documented_recipe_leads_the_interrupt_to_an_ask(tmp_path):
    loaded = settings.load("demo", tmp_path / "machine.toml", documented(), shipped=shipped.DIR)
    assert scheme_check.failure_asks(loaded.scheme("demo", "task")) == {ASK}
