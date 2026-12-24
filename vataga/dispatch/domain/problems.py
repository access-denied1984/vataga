"""What one problem is, when tasks share it and when it is over (ADR 0024). Pure.

One key has one problem, however many tasks wait for it. It is open until it is answered; a failure of the same key within `settle`
seconds of the answer is the same problem still, with its start and what was told of it. A problem of a service is answered also
when its last task stops waiting; the kinds of `STANDING` are open with no task and are answered only by name.
"""
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta

STANDING = ("settings", "machine")      # a problem of these kinds is one also when no task waits


@dataclass(frozen=True)
class Problem:
    key: str
    kind: str
    name: str
    reason: str
    since: datetime
    answered_at: datetime | None = None
    waiting: tuple[str, ...] = ()
    repair: str | None = None
    shown: dict[str, str] = field(default_factory=dict)      # place -> when it was told there

    @property
    def open(self):
        return self.answered_at is None


def met(before: Problem | None, key, kind, name, reason, ref, now: datetime, settle: int) -> Problem:
    """The problem of `key` after a failure met at `now` that `ref` waits for (None: no task does)."""
    if before is None or (not before.open and now - before.answered_at >= timedelta(seconds=settle)):
        before = Problem(key, kind, name, reason, now)
    waiting = before.waiting if ref is None or ref in before.waiting else (*before.waiting, ref)
    return replace(before, kind=kind, name=name, reason=reason, answered_at=None, waiting=waiting)


def answered(problem: Problem, now: datetime) -> Problem:
    return replace(problem, answered_at=now, waiting=()) if problem.open else problem


def left(problem: Problem, ref, now: datetime) -> Problem:
    """The problem once `ref` waits for it no more."""
    if ref not in problem.waiting:
        return problem
    waiting = tuple(other for other in problem.waiting if other != ref)
    if not waiting and problem.kind not in STANDING:
        return answered(problem, now)
    return replace(problem, waiting=waiting)
