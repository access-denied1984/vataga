"""The rule of a role's question (context `questions`, ADR 0003 decision 4)."""
import pytest

from vataga.questions.application import is_claim
from vataga.questions.domain.question import Limits, Option, question_of, question_problems, scheme_question

LIMITS = Limits("[a-z0-9][a-z0-9_-]{0,39}", 2, 20, 10, 10, 10, ("retry", "stop"))


def ask(**changed):
    return {"question": "who?", "options": [{"id": "by-hand", "label": "By hand"}], **changed}


def test_a_valid_question():
    found = question_of("worker", ask(kind="money", done=["code"], not_done="check"), LIMITS)
    assert (found.asker, found.text, found.kind, found.done, found.not_done, found.scheme) == ("worker", "who?", "money", ("code",), ("check",), False)
    assert found.options == (Option("by-hand", "By hand"),)
    assert question_problems(ask(), LIMITS) == []


def test_no_options():
    assert question_of("worker", {"question": "who?"}, LIMITS) is None
    assert question_problems({"question": "who?"}, LIMITS) == ["the question has no options: the data holds no `options`"]


def test_no_question_at_all():
    assert question_problems({}, LIMITS) == ["the data holds no `question`", "the question has no options: the data holds no `options`"]
    assert question_problems(None, LIMITS)


def test_an_option_of_the_engine_is_refused():
    data = ask(options=[{"id": "retry", "label": "Again"}])
    assert question_of("worker", data, LIMITS) is None
    assert question_problems(data, LIMITS) == ['"retry" is an option of the engine: give the option another id']


def test_a_bare_text_that_is_an_option_of_the_engine_is_refused():
    assert question_problems(ask(options=["stop"]), LIMITS) == ['"stop" is an option of the engine: give the option another id']


def test_bounds_are_told_with_their_numbers():
    data = ask(question="q" * 21, options=[{"id": "a", "label": "l" * 11, "detail": "d" * 11}], done=["x" * 11])
    assert question_problems(data, LIMITS) == [
        "`question` is longer than 20 characters (inbox.question_max)", "the label of option 1 is longer than 10 characters (inbox.label_max)",
        "the detail of option 1 is no text of at most 10 characters (inbox.detail_max)", "a line of `done` is longer than 10 characters (inbox.line_max)"]


def test_the_label_at_the_bound_passes():
    assert question_problems(ask(options=[{"id": "a", "label": "l" * 10}]), LIMITS) == []


def test_too_many_twice_the_same_and_two_recommended():
    one = {"id": "a", "label": "x", "recommended": True}
    assert question_problems(ask(options=[one, one, one]), LIMITS) == [
        "there are more than 2 options (inbox.options_max)", "two options have the same id", "more than one option is recommended"]


def test_a_scheme_question_takes_the_options_of_the_scheme():
    found = scheme_question("worker: round limit", "", ["one more round", "stop"])
    assert found.scheme and found.asker == "worker: round limit" and found.text == "worker: round limit"
    assert [o.id for o in found.options] == ["one more round", "stop"]



@pytest.mark.parametrize("kind, claims, expected", [("infrastructure", ["infrastructure"], True), ("money", ["infrastructure"], False),
                                                    ("", ["infrastructure"], False), ("", [""], False), ("x", [], False)])
def test_a_kind_is_a_claim_when_the_settings_list_it(kind, claims, expected):
    assert is_claim(kind, claims) is expected
