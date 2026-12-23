"""`run.history`: what the prompt of a role lists of its round (ADR 0003, decision 7); the rules are in `questions.domain.history`."""
from types import SimpleNamespace

from vataga import shipped
from vataga.engine import run, settings

LOADED = settings.load(None, machine_file="/nonexistent/machine.toml", shipped=shipped.DIR)
HANDED = {"step": "worker", "result": "done", "source": "role", "role": "worker", "data": {"summary": "s"}}
REVIEW = {"step": "reviewer", "result": "no go", "source": "role", "role": "reviewer", "data": {"findings": ["x"]}}
ANSWER = {"step": "worker", "result": "go on", "source": "owner", "data": {"text": "use the cache"}}


def told(entries, role="worker"):
    return run.history(SimpleNamespace(entries=entries, loaded=LOADED, engine=SimpleNamespace(repository="demo")), role)


def test_nothing_recorded_tells_nothing():
    assert told([]) == ""


def test_the_findings_since_the_hand_over_are_listed():
    assert told([HANDED, REVIEW]) == 'Recorded since you last handed over:\n- reviewer: no go {"findings": ["x"]}\n'


def test_an_answer_of_the_owner_is_listed_under_its_own_heading():
    assert told([HANDED, ANSWER]) == "Decisions of the owner in this round:\n- worker: go on use the cache\n"


def test_an_answer_of_the_owner_to_another_role_is_listed_too():
    assert "use the cache" in told([ANSWER], role="reviewer")


def test_an_earlier_round_is_not_listed():
    assert told([ANSWER, {"ended": "done", "source": "engine"}, HANDED, REVIEW]).startswith("Recorded since you last handed over:")
    assert "use the cache" not in told([ANSWER, {"ended": "done", "source": "engine"}])


def test_a_long_answer_is_cut_at_the_setting():
    long = {**ANSWER, "data": {"text": "a" * 1500}}
    text = told([long])
    assert "a" * 1000 in text and "a" * 1001 not in text and "(journal entry 0)" in text


def test_handover_before_role_rename_is_respected():
    old = {**HANDED, "role": "old-worker", "step": "old-worker"}
    entries = [REVIEW, old, {"role_renamed": {"old-worker": "worker"}}, ANSWER]
    assert told(entries) == "Decisions of the owner in this round:\n- worker: go on use the cache\n"


def test_an_owner_answer_and_the_findings_survive_a_later_orchestrator_answer():
    asked = {"step": "worker", "result": "ask_owner", "source": "role", "role": "worker", "data": {"question": "q2"}}
    orchestrated = {"step": "worker", "result": "go on", "source": "orchestrator", "data": {"text": "decided"}}
    text = told([ANSWER, REVIEW, asked, orchestrated])
    assert "- worker: go on use the cache" in text
    assert '- reviewer: no go {"findings": ["x"]}' in text
    assert "- worker: go on" in text.split("Recorded since")[1] and "decided" in text
