"""A question with no work and no decision is no progress (`docs/adr/0011-a-run-that-did-no-work-is-no-question.md`, decision 1)."""
from dataclasses import dataclass

from .question import ID_KEYS, _holder, _json_in, raw_options

NO_PROGRESS = "no progress"


@dataclass(frozen=True)
class Progress:
    committed: bool                 # the worktree's HEAD moved during the run
    continue_ids: tuple[str, ...]   # questions.continue_ids


def goes_on(option_id: str, continue_ids: tuple[str, ...]) -> bool:
    """The id is one of `continue_ids`, or one of them followed by "-" and more."""
    return any(option_id == one or option_id.startswith(f"{one}-") for one in continue_ids)


def _ids(raw):
    return [next((one[key] for key in ID_KEYS if isinstance(one.get(key), str)), one.get("label")) for one in raw]


def no_progress(data, progress: Progress) -> tuple[str, ...]:
    """The facts of decision 1 that hold, in this order: "no commit", "no kind", then "fewer than two options" or
    "an option that goes on: <id>". Empty (the result is a question) unless all three kinds of fact hold."""
    ask = _holder(data) or _json_in(data) or {}
    raw = raw_options(ask) or []
    ids = [one for one in _ids(raw) if isinstance(one, str)]
    if progress.committed or ask.get("kind"):
        return ()
    if len(raw) < 2:
        third = "fewer than two options"
    elif (found := next((one for one in ids if goes_on(one, progress.continue_ids)), None)) is not None:
        third = f"an option that goes on: {found}"
    else:
        return ()
    return ("no commit", "no kind", third)
