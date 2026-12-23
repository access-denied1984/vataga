"""`questions.domain.history`: what a role run is told of its round (ADR 0003, decision 7)."""
from vataga.questions.domain.history import History, history

PASSES = ["done"]
ASKED = {"step": "worker", "result": "ask_owner", "source": "role", "role": "worker", "data": {"question": "keep it?"}}
OWNER = {"step": "worker", "result": "keep", "source": "owner", "data": {"text": "Keep the card to Claude and Codex"}}
HANDED = {"step": "worker", "result": "done", "source": "role", "role": "worker", "data": {"summary": "s"}}
REVIEW = {"step": "reviewer", "result": "no go", "source": "role", "role": "reviewer", "data": {"findings": ["F1"]}}
ORCH = {"step": "orchestrator", "result": "answer", "source": "orchestrator", "role": "orchestrator", "data": {"text": "Use main.py"}}


def told(entries, role="worker", answer_max=1000, passes=PASSES):
    return history(list(enumerate(entries)), role, passes, answer_max)


def test_an_empty_round_tells_nothing():
    assert told([]) == History((), ())


def test_an_answer_of_the_owner_is_told_whatever_came_after():
    seen = told([ASKED, OWNER, HANDED, REVIEW, ASKED, ORCH])
    assert seen.owner_answers == ("- worker: keep Keep the card to Claude and Codex",)
    assert seen.since_hand_over == ('- reviewer: no go {"findings": ["F1"]}', '- worker: ask_owner {"question": "keep it?"}',
                                    '- orchestrator: answer {"text": "Use main.py"}')


def test_an_answer_of_the_owner_is_not_told_again_since_the_hand_over():
    seen = told([ASKED, OWNER])
    assert seen.owner_answers and not any("Keep the card" in line for line in seen.since_hand_over)


def test_since_the_hand_over_the_latest_review_is_told_after_a_question():
    seen = told([HANDED, REVIEW, ASKED, ORCH])
    assert any("F1" in line for line in seen.since_hand_over)


def test_what_came_before_the_hand_over_is_not_told_but_the_owners_answer_is():
    other = {**REVIEW, "data": {"findings": ["F0"]}}
    seen = told([other, ASKED, OWNER, HANDED])
    assert seen.since_hand_over == () and len(seen.owner_answers) == 1


def test_a_refused_result_is_not_told():
    refused = {"step": "worker", "result": "invalid question", "source": "role", "role": "worker", "data": {"problems": ["x"]}}
    assert told([refused]).since_hand_over == ()


def test_a_long_answer_is_cut_and_names_its_entry():
    long = {**OWNER, "data": {"text": "a" * 1500}}
    line = told([ASKED, long]).owner_answers[0]
    assert "a" * 1000 in line and "a" * 1001 not in line and "(journal entry 1)" in line


def test_the_index_is_the_journals_not_the_position_in_the_round():
    long = {**OWNER, "data": {"text": "a" * 200}}
    seen = history([(7, ASKED), (8, long)], "worker", PASSES, 100)
    assert "(journal entry 8)" in seen.owner_answers[0]


def test_an_answer_of_the_owner_to_any_role_is_told_to_every_role():
    for role in ("worker", "reviewer"):
        assert len(told([ASKED, OWNER], role=role).owner_answers) == 1


def test_an_answer_at_the_limit_is_not_cut():
    exact = {**OWNER, "data": {"text": "a" * 100}}
    assert "journal entry" not in told([exact], answer_max=100).owner_answers[0]


def test_owner_selected_answer_takes_precedence_over_triggering_result():
    entry = {**OWNER, "answer": "keep", "result": "ask_owner"}
    assert told([entry]).owner_answers == ("- worker: keep Keep the card to Claude and Codex",)


def test_selected_option_and_label_are_told_with_long_free_text():
    entry = {"step": "worker", "source": "owner", "result": "retry",
             "data": {"option": "keep", "label": "Keep the card", "text": "a" * 1500}}
    line = told([entry]).owner_answers[0]
    assert "keep" in line and "Keep the card" in line
    assert "a" * 1000 in line and "a" * 1001 not in line and "(journal entry 0)" in line
