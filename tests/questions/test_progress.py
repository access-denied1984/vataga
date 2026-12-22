"""A question with no work and no decision is no progress (ADR 0011, decision 1)."""
from vataga.questions.domain.progress import NO_PROGRESS, Progress, goes_on, no_progress

IDS = ("continue", "resume", "proceed", "retry", "reassign")
IDLE = Progress(committed=False, continue_ids=IDS)


def ask(*ids, **more):
    return {"question": "how?", "options": [{"id": i, "label": i} for i in ids], **more}


def test_the_result_is_named():
    assert NO_PROGRESS == "no progress"


def test_an_id_goes_on_when_it_is_listed_or_starts_with_one_and_a_dash():
    assert goes_on("continue", IDS)
    assert goes_on("continue-worker", IDS)
    assert goes_on("retry-worker", IDS)
    assert not goes_on("continued", IDS)
    assert not goes_on("owner", IDS)
    assert not goes_on("continue", ())


def test_one_option_and_nothing_committed_is_no_progress():
    assert no_progress(ask("owner"), IDLE) == ("no commit", "no kind", "fewer than two options")


def test_two_options_one_of_them_going_on_is_no_progress():
    assert no_progress(ask("retry-worker", "owner"), IDLE) == ("no commit", "no kind", "an option that goes on: retry-worker")


def test_two_options_that_decide_are_a_question():
    assert no_progress(ask("lost-only", "all-aborts"), IDLE) == ()


def test_a_kind_is_a_question():
    assert no_progress(ask("owner-key", kind="keys"), IDLE) == ()


def test_a_commit_is_a_question():
    assert no_progress(ask("continue"), Progress(True, IDS)) == ()


def test_no_options_at_all_is_no_progress():
    assert no_progress({"question": "how?"}, IDLE) == ("no commit", "no kind", "fewer than two options")


def test_the_ids_are_the_settings():
    assert no_progress(ask("keep-going"), Progress(False, ("keep-going",))) == ("no commit", "no kind", "fewer than two options")
    assert no_progress(ask("keep-going", "owner"), Progress(False, ("keep-going",))) == ("no commit", "no kind", "an option that goes on: keep-going")
    assert no_progress(ask("keep-going", "owner"), IDLE) == ()


def test_the_question_may_be_written_as_text_with_other_keys():
    assert no_progress('{"ask": "how?", "choices": ["continue"]}', IDLE) == ("no commit", "no kind", "fewer than two options")
