"""What one problem is, when tasks share it and when it is over (ADR 0024). Pure.

One key has one problem, however many tasks wait for it. It is open until it is answered; a failure of the same key within `settle`
seconds of the answer is the same problem still, with its start and what was told of it. A problem of a service is answered also
when a step of a task that waits for it gets through, and when its last task stops waiting, unless a pass still holds it; the kinds of `STANDING` are open with no
task and are answered only by name. A problem of a service that gave a discovery pass no answer is open with no task too, until a pass of
each such repository is answered. A problem of the engine is a cause tasks wait for repair (ADR 0022): who waits for it is said by
their journals alone (`held`), so no step that passes or fails takes a task off it, and it holds back no call.

On a fleet a runner reports its open problems to the hub. A service account is one problem of all machines, with the tasks of each
beside those of the hub; a problem of another kind is the machine's own and is named after it. It stays open while a runner reports it.
"""
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta

STANDING = ("settings", "machine")      # a problem of these kinds is one also when no task waits
ENGINE = "engine"       # the kind of the problem of a cause tasks wait for repair
REPAIR_WAIT = "waits for repair"        # its name
PLACES = ("queue", "inbox", "telegram")     # where a problem can be shown
SEEN = "seen"       # in `shown`: the owner put its row in the inbox away
LOGIN = "the login is refused"      # how the reason of a refused login begins: waiting does not cure it
# what the error of a service says of itself (`reason`) -> how the problem's reason begins
WHAT = {"login": LOGIN, "rate_limited": "rate limited", "transient": "does not answer"}
# the failure kind of a hold of a provider -> the same `reason`; any other kind is `transient`
HELD_FOR = {"auth": "login", "limit": "rate_limited"}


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
    shown: dict[str, str] = field(default_factory=dict)      # place (or `SEEN`) -> when it was told there
    elsewhere: dict[str, tuple[str, ...]] = field(default_factory=dict)      # on a hub: runner that reports it -> its tasks that wait
    answered_here: datetime | None = None      # on a hub: when it was over here while a runner still reported it
    unread: tuple[str, ...] = ()      # the repositories whose discovery pass the service gave no answer

    @property
    def open(self):
        return self.answered_at is None

    @property
    def held_here(self):
        """Whether something here keeps it open: a task that waits, or a pass with no answer."""
        return bool(self.waiting or self.unread)

    @property
    def tasks(self) -> tuple[str, ...]:
        """The tasks that wait for it, here and at the runners."""
        return tuple(dict.fromkeys([*self.waiting, *(ref for refs in self.elsewhere.values() for ref in refs)]))


def met(before: Problem | None, key, kind, name, reason, ref, now: datetime, settle: int) -> Problem:
    """The problem of `key` after a failure met at `now` that `ref` waits for (None: no task does)."""
    if before is None or (not before.open and now - before.answered_at >= timedelta(seconds=settle)):
        before = Problem(key, kind, name, reason, now)
    waiting = before.waiting if ref is None or ref in before.waiting else (*before.waiting, ref)
    return replace(before, kind=kind, name=name, reason=reason, answered_at=None, waiting=waiting, answered_here=None)


def missed(before: Problem | None, key, name, reason, repository, now: datetime, settle: int) -> Problem:
    """The problem of the service `key` after it gave a discovery pass of `repository` no answer at `now`."""
    problem = met(before, key, "service", name, reason, None, now, settle)
    return problem if repository in problem.unread else replace(problem, unread=(*problem.unread, repository))


def heard(problem: Problem, repository, now: datetime) -> Problem:
    """The problem once a discovery pass of `repository` is answered, or none is made any more."""
    if repository not in problem.unread:
        return problem
    left_over = replace(problem, unread=tuple(other for other in problem.unread if other != repository))
    return left_over if left_over.held_here else answered(left_over, now)


def held_providers(waits, hold_of, account_of) -> dict[str, tuple[str, str, tuple[str, ...]]]:
    """`{account: (provider, reason, refs)}` of the holds tasks wait for. `waits`: `[(ref, models)]`, the models a hold had closed when
    the task found none open; `hold_of(model)`: the hold in force on it (`kind`, `reason`, `at`, `streak`), else None. A task waits
    while every one of its models is still held: with one let go its role may have an open model again. A hold with no `streak`
    has been followed by a run that succeeded, and makes no problem."""
    found: dict[str, tuple[list, dict]] = {}
    for ref, models in waits:
        holds = {model: hold_of(model) for model in models}
        if not holds or any(hold is None for hold in holds.values()):
            continue
        for model, hold in holds.items():
            if hold.streak:
                provider = model.partition(":")[0]
                behind, refs = found.setdefault(account_of(provider), ([], {}))
                behind.append((provider, hold))
                refs[ref] = None
    result = {}
    for account, (behind, refs) in found.items():
        provider, hold = min(behind, key=lambda one: (one[1].kind != "auth", one[1].at))      # a refused login first: the owner mends it
        result[account] = (provider, reason_of(HELD_FOR.get(hold.kind, "transient"), hold.reason), tuple(refs))
    return result


def holding(before: Problem | None, key, name, reason, refs, now: datetime, settle: int) -> Problem:
    """The problem of a held provider that `refs`, and no other task, wait for now."""
    return replace(met(before, key, "service", name, reason, None, now, settle), waiting=tuple(refs))


def answered(problem: Problem, now: datetime) -> Problem:
    """The problem once it is over here: no task here waits, and it is closed unless a runner still reports it."""
    if not problem.open:
        return problem
    here = now if problem.elsewhere and problem.held_here else problem.answered_here
    return replace(problem, answered_at=None if problem.elsewhere else now, waiting=(), unread=(), answered_here=here)


def held(before: Problem | None, key, cause, tasks, looked, now: datetime) -> Problem | None:
    """The problem of `key` once the journals of the repositories `looked` say that `tasks` wait for its `cause`; the tasks of other
    repositories wait on. None: there was no problem and there is none. One that was answered begins anew."""
    standing = before is not None and before.open
    others = [ref for ref in before.waiting if ref.rpartition("#")[0] not in looked] if standing else []
    waiting = tuple(sorted({*others, *tasks}))
    if not waiting:
        return None if before is None else answered(before, now)
    if not standing:
        before = Problem(key, ENGINE, REPAIR_WAIT, cause, now)
    return replace(before, waiting=waiting)


def left(problem: Problem, ref, now: datetime) -> Problem:
    """The problem once a step of `ref` says that it waits for it no more."""
    return problem if problem.kind == ENGINE else dropped(problem, ref, now)


def dropped(problem: Problem, ref, now: datetime) -> Problem:
    """The problem without `ref`, whatever its kind: nothing steps it again."""
    if ref not in problem.waiting:
        return problem
    waiting = tuple(other for other in problem.waiting if other != ref)
    if not waiting and not problem.unread and problem.kind not in STANDING:
        return answered(problem, now)
    return replace(problem, waiting=waiting)


def passed(problem: Problem, ref, now: datetime) -> Problem:
    """The problem once a step of `ref` has got through: a service it waited for answers, so no task waits for it any more. The
    passes with no answer stay: each ends with a pass of its own repository."""
    if ref in problem.waiting and problem.kind not in (*STANDING, ENGINE):
        return replace(problem, waiting=()) if problem.unread else answered(problem, now)
    return left(problem, ref, now)


def of_machine(problem: Problem, machine) -> Problem:
    """A problem `machine` reports, as its hub keys and names it."""
    if problem.kind == "service":
        return problem
    return replace(problem, key=f"{problem.key}:{machine}", name=f"{problem.name} on {machine}")


def gathered(reports) -> dict[str, tuple[Problem, dict[str, tuple[str, ...]]]]:
    """`{key: (problem, {machine: tasks})}` of `reports`, `{machine: [its open problems]}`: the problem since its first start, with the
    reason of a refused login where one machine meets that, for the owner mends it."""
    found: dict[str, list] = {}
    for machine, problems in sorted(reports.items()):
        for problem in problems:
            one = of_machine(problem, machine)
            found.setdefault(one.key, []).append((machine, one))
    result = {}
    for key, behind in found.items():
        first = min((one for _, one in behind), key=lambda one: (not one.reason.startswith(LOGIN), one.since))
        result[key] = (replace(first, since=min(one.since for _, one in behind)), {machine: one.waiting for machine, one in behind})
    return result


def reported(before: Problem | None, one: Problem, elsewhere, now: datetime, settle: int) -> Problem:
    """The problem of the hub once runners report `one` with their tasks `elsewhere`. What the hub itself met keeps its own words.
    A report with the start of the closed problem is that problem still: its runner was not heard for a while."""
    if before is None or (not before.open and before.since != one.since and now - before.answered_at >= timedelta(seconds=settle)):
        before = replace(one, waiting=(), answered_at=None, shown={})
    said = before if before.held_here else one
    return replace(before, name=said.name, reason=said.reason, repair=said.repair, answered_at=None, elsewhere=elsewhere)


def unreported(problem: Problem, now: datetime) -> Problem:
    """The problem once no runner reports it."""
    if not problem.elsewhere:
        return problem
    alone = replace(problem, elsewhere={})
    return alone if alone.held_here else answered(alone, now)


def reason_of(reason, message):
    """The reason of the problem a failure opens: what is wrong, then the first line the service or its adapter said."""
    said = (message.strip().splitlines() or [""])[0][:200]
    what = WHAT.get(reason, WHAT["transient"])
    return f"{what}: {said}" if said else what


def waited_for(problem: Problem) -> bool:
    """Whether it is shown at all: it is open, and a task or a pass waits for it or it needs none."""
    return problem.open and (bool(problem.tasks or problem.unread) or problem.kind in STANDING)


def may_ask(problems, ref, asking) -> bool:
    """Whether `ref` may call now: a service that is down is asked with one call at a time, so not while another task of `asking`
    (those whose call is under way) waits for a service `ref` waits for."""
    return not any(problem.open and problem.kind not in (*STANDING, ENGINE) and ref in problem.waiting
                   and any(other != ref and other in asking for other in problem.waiting) for problem in problems)


def counts_from(problem: Problem | None, written: datetime) -> datetime | None:
    """From when a write made at `written` is counted as open, `problem` being its service's: from the answer of the service when that
    came later, and None while it is down, when the write has no notice of its own. A service only runners report is not down here:
    one that answered here counts from that answer."""
    if problem is None:
        return written
    if problem.answered_here is not None:
        return max(written, problem.answered_here)
    if problem.elsewhere and not problem.held_here:
        return written
    return None if problem.open else max(written, problem.answered_at)


def due(problem: Problem, table: dict, now: datetime) -> Problem:
    """The problem with each place of `table` (place -> seconds from its start) marked whose time has come."""
    if not waited_for(problem):
        return problem
    come = {place: now.isoformat() for place in PLACES
            if place in table and place not in problem.shown and now - problem.since >= timedelta(seconds=table[place])}
    return replace(problem, shown={**problem.shown, **come}) if come else problem


def visible(problem: Problem, place: str) -> bool:
    return waited_for(problem) and place in problem.shown and not (place == "inbox" and SEEN in problem.shown)


def seen(problem: Problem, since: datetime, now: datetime) -> Problem:
    """`seen` of the problem that began at `since`: of an earlier one it puts nothing away."""
    if not problem.open or problem.since != since:
        return problem
    return replace(problem, shown={**problem.shown, SEEN: now.isoformat()})
