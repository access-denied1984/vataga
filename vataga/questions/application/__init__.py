"""What the legacy code calls of the context `questions`; the rules are in `..domain`."""
from dataclasses import asdict

from ..domain.answer import answer_problems, owner_note
from ..domain.history import History, history
from ..domain.progress import NO_PROGRESS, Progress, goes_on, no_progress
from ..domain.question import Limits, Option, Question, is_claim, question_of as _question_of, question_problems, raw_options, scheme_question

__all__ = ["History", "history_of", "NO_PROGRESS", "Progress", "answer_problems", "goes_on", "no_progress", "owner_note", "Limits", "Option", "Question", "check_question", "is_claim", "limits_of", "question_of", "raw_options", "scheme_question"]


def limits_of(loaded) -> Limits:
    """The limits of the loaded settings."""
    values = {name: loaded.value(f"inbox.{name}") for name in ("option_id", "options_max", "question_max", "label_max", "detail_max", "line_max")}
    return Limits(**values, engine_options=tuple(loaded.value("inbox.actions")))


def recorded_limits(loaded) -> dict:
    """The limits as a journal entry holds them."""
    return asdict(limits_of(loaded))


def check_recorded_question(data, limits: dict) -> list[str]:
    """`check_question` against limits a journal entry holds."""
    return question_problems(data, Limits(**{**limits, "engine_options": tuple(limits["engine_options"])}))


def check_question(data, loaded) -> list[str]:
    """What makes `data` no valid question under the loaded settings; [] when it is one."""
    return question_problems(data, limits_of(loaded))


def question_of(asker: str, data, loaded) -> Question | None:
    return _question_of(asker, data, limits_of(loaded))


def history_of(round_entries, role: str, loaded, repository: str | None = None, resolve_role=None) -> History:
    """What the prompt of `role` tells of its round, under the loaded settings (`roles.<role>.passes`, and the repository's
    `questions.history_answer_max`, the shipped one without a repository)."""
    key = "questions.history_answer_max"
    answer_max = loaded.repository_value(repository, key) if repository else loaded.value(f"repository_defaults.{key}")
    passes = loaded.value(f"roles.{role}.passes", [])
    return history(round_entries, role, [*passes, "step"] if passes else [], answer_max, resolve_role)      # `step`: a step of a plan was handed over
