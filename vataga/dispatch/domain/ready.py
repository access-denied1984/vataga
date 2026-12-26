"""The ready tasks: what an event or a step's outcome makes of a task."""
from collections import Counter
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
          next_pass: float | None, branches: int = 1) -> After:
    """The task after a step whose decision is of `kind` (`step`, `wait`, `ask` or `end`): an End ends it; a wait that is due at a time is ready then; another branch, or a next step, is ready at once; a
    wait that the next read may end (a `retry` with a note) is ready at the repository's next discovery pass; the rest waits for an event.
    The lease stays while a run of the task goes on; such a task is ready at once only for another of its `branches` (the agents it may hold):
    one stays launchable (`more`), or this step recorded a result."""
    keep = running > 0
    if kind == "end":
        return After(True, False, None, "")
    if retry_at is not None:
        return After(False, keep, retry_at, "retry")
    if keep:
        again = kind == "step" and (more or result not in (None, "started") and branches > 1)
        return After(False, True, now, "step ended") if again else After(False, True, None, "")
    if more:
        return After(False, False, now, "step ended")
    if kind == "ask":
        return After(False, False, None, "")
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


def base_moved(waiting: dict[str, str], seen: dict[str, str], heads: dict[str, str | None]) -> list[str]:
    """The tasks of `waiting` (`{reference: base branch}`) whose base is at another head than the one `seen` before."""
    return [reference for reference, base in waiting.items() if base in seen and heads.get(base) not in (None, seen[base])]


def blockers_moved(blocked: dict[str, list[str]], seen: dict[str, int], marks: dict[str, int]) -> list[str]:
    """The tasks of `blocked` (`{reference: its blockers}`) with a blocker whose journal has another length (`marks`) than the one `seen`
    before: a blocker that went on may offer the branch and the PR to stack on."""
    return [reference for reference, blockers in blocked.items()
            if any(blocker in seen and marks.get(blocker) != seen[blocker] for blocker in blockers)]


def unlisted_to_read(references: list[str], listed: set[str], closed: set[str]) -> list[str]:
    """The known tasks whose facts a discovery pass reads besides those it listed. One known closed is not read again (a reopened one is
    listed again), so the reads do not grow with the history."""
    return [reference for reference in references if reference not in listed and reference not in closed]


class Read(NamedTuple):
    """A task between a step and the facts it asked for: its class (`rank`), its place in the order (`key`), since when it waits, and whether
    a step of it may be taken now (`startable`)."""
    reference: str
    rank: int
    key: tuple
    since: float
    startable: bool


def yields_to_a_read(rank: int, key: tuple, free: int, room: dict[str, int], reads: list[Read], taken: list[str], now: float, hold: float) -> bool:
    """Whether a task of class `rank` and place `key` leaves the `free` slots alone. A task with work (0, 1) never does. The slots are kept
    for the begun tasks with work that wait for their facts, and, from a task not begun (3), for those not begun that are higher in the order
    and may be begun now; each for less than `hold` seconds. One already `taken` has its slot. No more slots are kept for the tasks of a
    repository than it has left: its `room`, less the slots `taken` for it now."""
    if rank < 2:
        return False
    waiting = Counter(repository_of(read.reference) for read in reads
                      if now - read.since < hold and read.reference not in taken
                      and (read.rank < 2 or (rank == 3 and read.rank == 3 and read.startable and read.key < key)))
    used = Counter(map(repository_of, taken))
    kept = sum(max(0, min(count, room.get(repository, 0) - used[repository])) for repository, count in waiting.items())
    return 0 < kept >= free


def repository_of(reference: str) -> str:
    return reference.rpartition("#")[0]


def ended(entries: list[dict]) -> bool:
    """Whether the last round of a journal ended and its closing step ran: an `ended` entry that a step with an `ok` or a `kept` result
    followed (`journal_class`'s `ended` without the workflow's own names)."""
    last = max((i for i, e in enumerate(entries) if "ended" in e), default=-1)
    return last >= 0 and any(e.get("step") and e.get("result") in ("ok", "kept") for e in entries[last + 1:])


def records_over(now: float, until: float, reading: bool, running: bool) -> bool:
    """Whether the recording of the finished runs found at a start is over: its time (`until`) has passed, or no read is under way
    (`reading`) and no step that is not hung runs (`running`)."""
    return now >= until or not (reading or running)


def pause_notices(paused: list) -> dict:
    """What each repository's notice of paused reads is to tell: the account's reserve for the first repository that reads through a paused
    account, else None. `paused` is `[(repository, (account, reserve) or None)]`."""
    notices, told = {}, set()
    for repository, found in paused:
        notices[repository] = None
        if found is not None and found[0] not in told:
            told.add(found[0])
            notices[repository] = found[1]
    return notices


def tell_again(told: dict, repository: str, reserve) -> bool:
    """Whether the repository's notice is to be asked anew: at the first look at it, and when the reset it tells (`told`; None: no notice)
    is no longer that of `reserve`."""
    return repository not in told or told[repository] != (None if reserve is None else reserve.reset)


FROM_THE_QUEUE = ("tracker queue", "epics")      # the `starts_from` whose references are those of the queue


def leaves_queue(listed: bool, starts_from: str, begun: bool) -> bool:
    """Whether a known task left the queue before it was begun: a pass no longer lists it, its workflow takes from the queue, and it was not
    begun."""
    return not listed and starts_from in FROM_THE_QUEUE and not begun


def left_before_start(starts_from: str, listed: Callable[[], bool]) -> bool:
    """Whether a task about to be begun left the queue. `listed()` tells whether the queue, read now, still lists it; it is asked only of a task
    of the queue."""
    return starts_from in FROM_THE_QUEUE and leaves_queue(listed(), starts_from, False)
