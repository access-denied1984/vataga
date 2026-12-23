"""The rules of an ask a failing step leads to: how long its question stands, who is asked, and what `retry` does to the round."""
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import pytest

from vataga.engine import daemon, inbox, interpret, replay, scheme_check
from vataga.engine.agent import RUNNING
from vataga.engine.decisions import Ask, Step
from vataga.engine.journal import Journal
from vataga.engine.settings import SettingsLive
from tests.engine.test_repair_wait import NOW, facts, raised, task
from tests.product.update_world import UpdateWorld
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


def test_the_owners_retry_tries_the_step_and_a_step_that_still_fails_is_asked_again(tmp_path):
    world = UpdateWorld(tmp_path, engine_extra=documented(), start=datetime.now(timezone.utc))      # failures are aged by the journal's `at`
    world.engine("alpha").now = world.clock.now
    try:
        engine, ref, journal = world.engine("alpha"), world.ref("alpha", 1), Journal("alpha", "1", world.state)

        def boom(*args):
            raise RuntimeError("boom")
        engine.git.push = boom

        def questions_asked():
            return sum("asked" in entry for entry in journal.read())

        def turns_until(reached):
            for _ in range(100):
                world.advance(world.poll_interval + 1)
                world.tick()
                world.wait_until(lambda: all(f.done() for f in list(world.daemon.busy.values())), what="the steps to end")
                for handle, state in list(world.agent.state.items()):
                    if state == RUNNING:
                        world.agent.finish(handle)
                if reached():
                    return
            raise AssertionError(journal.read()[-10:])
        turns_until(lambda: questions_asked() == 1)
        inbox.record(engine, ref, "retry")
        daemon.wake(engine.state, ref.text(), engine.loaded)
        turns_until(lambda: questions_asked() == 2)
        assert sum(entry.get("error") == "push" for entry in journal.read()) == 6
        assert [entry["asked"] for entry in inbox.open_asks(journal.read())] == [ASK]
    finally:
        world.stop()
