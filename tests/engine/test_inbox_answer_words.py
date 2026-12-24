"""`inbox.resolve_answer`, `inbox.item_of_api` and the question lines of `inbox.render`: what the command line shows and answers."""
import pytest

from vataga.engine import api_json, inbox
from vataga.questions.domain.question import Option, Question

QUESTION = Question("worker", "who?", (Option("by-hand", "by hand", recommended=True), Option("other-way", "other way")))


def item(question=QUESTION, options=("retry", "stop")):
    return inbox.Item("o/r#1", "1", "task 1", "worker", list(options), None, "", None, question=question, qid="o/r#1@0")


def test_a_role_option_is_answered_as_a_choice():
    assert inbox.resolve_answer(item(), "other-way", None) == {"choice": "other-way", "text": None}


def test_an_option_of_the_engine_is_answered_as_an_option():
    assert inbox.resolve_answer(item(), "retry", "again") == {"option": "retry", "text": "again"}


def test_words_alone_are_the_owners_own_answer():
    assert inbox.resolve_answer(item(), None, "do it by hand") == {"choice": None, "text": "do it by hand"}


def test_words_go_with_a_role_option():
    assert inbox.resolve_answer(item(), "by-hand", "now") == {"choice": "by-hand", "text": "now"}


def test_an_id_that_is_nobodys_option_names_both_lists():
    with pytest.raises(inbox.UnknownOption) as raised:
        inbox.resolve_answer(item(), "zzz", None)
    message = str(raised.value)
    assert all(name in message for name in ("by-hand", "other-way", "retry", "stop")) and raised.value.options == ["by-hand", "other-way", "retry", "stop"]


def test_no_option_and_no_words_is_refused():
    with pytest.raises(inbox.UnknownOption):
        inbox.resolve_answer(item(), None, None)


def test_an_ask_that_is_no_question_passes_the_option_on():
    assert inbox.resolve_answer(item(None, ("yes", "stop")), "yes", None) == {"option": "yes", "text": None}


def test_render_shows_the_question_and_both_lists():
    text = "\n".join(inbox.render([item()]))
    assert "asks: who?" in text
    assert "options of the role: by-hand (recommended), other-way" in text
    assert "options of the engine: retry, stop" in text


def test_the_item_of_the_daemons_row_keeps_the_question():
    found = item()
    row = api_json.item(found, found.qid)
    again = inbox.item_of_api(row)
    assert (again.reference, again.step, again.options, again.qid, again.question.text, again.question.options) == \
        (found.reference, "worker", ["retry", "stop"], found.qid, "who?", QUESTION.options)
    assert inbox.render([again]) == inbox.render([found])
