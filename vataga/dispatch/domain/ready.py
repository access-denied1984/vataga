"""The ready tasks: what an event or a step's outcome makes of a task."""
from typing import Callable, NamedTuple

from vataga.dispatch.domain.lease import Ready

EVENT_KINDS = ("hook", "changed", "read", "answered", "chat", "stop", "run ended", "step ended", "retry", "lease lost", "settings")


class After(NamedTuple):
    """What a step's outcome leaves of its task: whether it ended, whether its lease is kept (a run of the task goes on), and when it is
    ready again (`due`, with the `reason` of its row; None: it waits for an event)."""
    ended: bool
    keep: bool
    due: float | None
    reason: str


def after(kind: str, result, more: bool, retry_at: float | None, retry: bool, note: str, now: float, running: int,
          next_pass: float | None) -> After:
    """The task after a step whose decision is of `kind` (`step`, `wait`, `ask` or `end`): an End ends it; a wait that is due at a time is ready then; another branch, or a next step, is ready at once; a
    wait that the next read may end (a `retry` with a note) is ready at the repository's next discovery pass; the rest waits for an event.
    The lease stays while a run of the task goes on."""
    keep = running > 0
    if kind == "end":
        return After(True, False, None, "")
    if retry_at is not None:
        return After(False, keep, retry_at, "retry")
    if more:
        return After(False, keep, now, "step ended")
    if keep or kind == "ask":
        return After(False, keep, None, "")
    if kind == "wait":
        due = next_pass if retry and note else None
        return After(False, False, due, "retry" if due is not None else "")
    if kind == "step":
        return After(False, False, now if result is not None else next_pass, "step ended" if result is not None else "retry")
    return After(False, False, None, "")


def order(ready: list[Ready], class_of: Callable[[str], int], sort_key: Callable[[str], tuple]) -> list[Ready]:
    """The ready tasks in the order the daemon uses: by class (a finished run or a step to record first, another begun task, a task
    that waits for the owner, a task not begun), then by `sort_key`, then by when they became ready."""
    return sorted(ready, key=lambda item: (class_of(item.reference), sort_key(item.reference), item.due, item.since, item.reference))


def with_repairs(order: list[str], repairs: list[str], place: str) -> list[str]:
    """The order the queue is read in: the owner's `order`, with the tasks of a repair (`repairs`) before it (`place` "first") or after it
    ("last"), or left out ("none"). A task the owner named keeps his place."""
    added = [] if place == "none" else [reference for reference in repairs if reference not in order]
    return [*added, *order] if place == "first" else [*order, *added]


def ended(entries: list[dict]) -> bool:
    """Whether the last round of a journal ended and its closing step ran: an `ended` entry that a step with an `ok` or a `kept` result
    followed (`journal_class`'s `ended` without the workflow's own names)."""
    last = max((i for i, e in enumerate(entries) if "ended" in e), default=-1)
    return last >= 0 and any(e.get("step") and e.get("result") in ("ok", "kept") for e in entries[last + 1:])
