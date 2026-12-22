"""The rule of an answer to a question and the note the owner is shown beside the question the answering role left."""
import pytest

from vataga.questions.application import answer_problems, owner_note

RECORD = {"ids": ["by-hand", "other-way"], "scheme": False, "claim": False, "answers": ["answer"], "escalates": ["escalate"]}
SCHEME = {**RECORD, "ids": ["one more round", "stop"], "scheme": True}


@pytest.mark.parametrize("data", [{"option": "by-hand", "text": "go"}, {"text": "in words alone"}, {"option": "", "text": "go"}])
def test_a_valid_answer_has_no_problem(data):
    assert answer_problems("answer", data, RECORD) == []


def test_an_option_nobody_offered_is_named():
    [problem] = answer_problems("answer", {"option": "zzz", "text": "go"}, RECORD)
    assert '"zzz" is none of the options' in problem and "by-hand, other-way" in problem


@pytest.mark.parametrize("data", [{}, {"option": "by-hand"}, {"option": "by-hand", "text": "  "}, "text"])
def test_an_answer_without_a_text_is_refused(data):
    assert answer_problems("answer", data, RECORD) == ["the answer carries no `text`"]


def test_an_answer_to_the_ask_of_the_scheme_names_one_of_its_options():
    assert answer_problems("answer", {"option": "stop"}, SCHEME) == []
    assert answer_problems("answer", {"option": "retry", "text": "go"}, SCHEME)
    assert answer_problems("answer", {"text": "go"}, SCHEME)


def test_an_escalation_carries_a_reason():
    assert answer_problems("escalate", {}, RECORD) == ["an escalation carries a `reason`"]
    assert answer_problems("escalate", {"reason": "the spec is silent"}, RECORD) == []


def test_the_escalation_of_a_claim_carries_its_evidence():
    claim = {**RECORD, "claim": True}
    assert answer_problems("escalate", {"reason": "x"}, claim)
    assert answer_problems("escalate", {"reason": "x", "evidence": {"command": "make", "exit": 2}}, claim) == ["the `evidence` of the escalation lacks `tail`"]
    assert answer_problems("escalate", {"reason": "x", "evidence": {"command": "make", "exit": 2, "tail": "boom"}}, claim) == []


def test_a_verdict_that_neither_answers_nor_escalates_is_not_checked():
    assert answer_problems("failed", {}, RECORD) == []


def test_the_note_holds_each_part_of_the_last_result_in_order():
    entry = {"role": "orchestrator", "result": "escalate", "data": {"reason": "the spec is silent", "evidence": {"command": "make", "exit": 2, "tail": "boom"},
                                                                    "problems": ["p1", "p2"]}}
    assert owner_note(entry) == "the spec is silent\nmake: exit 2\nboom\np1\np2"


def test_the_note_of_a_run_that_left_no_result_names_the_role():
    assert owner_note({"role": "orchestrator", "result": "failed"}) == "the orchestrator left no result"
    assert owner_note({"role": "orchestrator", "result": "failed", "data": {"reason": "timed out"}}) == "timed out"


def test_the_note_of_a_changed_worktree_says_so():
    assert owner_note({"role": "advisor", "result": "changed", "data": {"head": "h"}}) == "the head moved or a tracked file changed under the advisor"
