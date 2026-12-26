"""The use cases over the store of problems; the rules are `vataga/dispatch/domain/problems.py`, whose names other code takes from here."""
from typing import ContextManager, Protocol

from vataga.dispatch.domain import problems as rules
from vataga.dispatch.domain.problems import ENGINE, LOGIN, PLACES, Problem, held_providers, may_ask, reason_of, waited_for

__all__ = ["ENGINE", "LOGIN", "PLACES", "Problem", "Store", "answered", "counts_from", "drop", "heard", "held", "held_providers", "leave", "may_ask", "missed", "open_problems", "passed", "reason_of", "repairs_held", "reported", "seen", "show", "visible", "wait", "waited_for"]


class Store(Protocol):
    def read(self) -> dict[str, Problem]:
        """Every problem by its key, the answered ones too."""
        ...

    def changing(self) -> ContextManager[dict[str, Problem]]:
        """The same, read and written as one step under the store's lock: what the block leaves in it is kept."""
        ...


def wait(store: Store, key, kind, name, reason, ref, now, settle) -> Problem:
    with store.changing() as found:
        found[key] = rules.met(found.get(key), key, kind, name, reason, ref, now, settle)
        return found[key]


def missed(store: Store, key, name, reason, repository, now, settle):
    """A discovery pass of `repository` got no answer from the service `key`."""
    with store.changing() as found:
        found[key] = rules.missed(found.get(key), key, name, reason, repository, now, settle)


def heard(store: Store, repository, now):
    """A discovery pass of `repository` is answered, or none is made any more."""
    with store.changing() as found:
        for key, problem in found.items():
            found[key] = rules.heard(problem, repository, now)


def leave(store: Store, ref, now):
    with store.changing() as found:
        for key, problem in found.items():
            found[key] = rules.left(problem, ref, now)


def drop(store: Store, ref, now):
    """Nothing steps `ref` again: it waits for no problem."""
    with store.changing() as found:
        for key, problem in found.items():
            found[key] = rules.dropped(problem, ref, now)


def repairs_held(store: Store, waits, looked, now) -> bool:
    """Bring the problems of the causes up to `waits` (`{key: (cause, tasks)}`), what the journals of the repositories `looked` say.
    Whether one of them changed."""
    with store.changing() as found:
        before = dict(found)
        for key in {*waits, *(key for key, problem in found.items() if problem.kind == ENGINE and problem.open)}:
            cause, tasks = waits.get(key, ("", ()))
            problem = rules.held(found.get(key), key, cause, tasks, looked, now)
            if problem is not None:
                found[key] = problem
        return found != before


def passed(store: Store, ref, now, keep=()):
    """A step of `ref` has got through; it says nothing of the problems of `keep`."""
    with store.changing() as found:
        for key, problem in found.items():
            if key not in keep:
                found[key] = rules.passed(problem, ref, now)


def held(store: Store, wanted, ours, now) -> bool:
    """The problems of the held providers: `wanted` is `{key: (name, reason, refs, settle)}`; every other key of `ours` (those of the
    providers) is answered. Whether any problem changed."""
    with store.changing() as found:
        before = dict(found)
        for key, (name, reason, refs, settle) in wanted.items():
            found[key] = rules.holding(found.get(key), key, name, reason, refs, now, settle)
        for key in set(ours) - set(wanted):
            if key in found:
                found[key] = rules.answered(found[key], now)
        return found != before


def reported(store: Store, reports, settle_of, now) -> bool:
    """On a hub: `reports`, `{machine: [its open problems]}`, are all that its runners report now; `settle_of(problem)` is the
    problem's `settle`. Whether any problem changed."""
    wanted = rules.gathered(reports)
    with store.changing() as found:
        before = dict(found)
        for key, (one, elsewhere) in wanted.items():
            found[key] = rules.reported(found.get(key), one, elsewhere, now, settle_of(one))
        for key in set(found) - set(wanted):
            found[key] = rules.unreported(found[key], now)
        return found != before


def answered(store: Store, key, now) -> tuple[str, ...]:
    """What `key` names works again; the tasks that waited for it until now."""
    with store.changing() as found:
        before = found.get(key)
        if before is None:
            return ()
        found[key] = rules.answered(before, now)
        return before.waiting if before.open else ()


def counts_from(store: Store, key, written):
    """`rules.counts_from` for a write of the service of `key`."""
    return rules.counts_from(store.read().get(key), written)


def open_problems(store: Store) -> list[Problem]:
    """The open problems, the earliest first."""
    return sorted((problem for problem in store.read().values() if problem.open), key=lambda problem: (problem.since, problem.key))


def show(store: Store, table_of, now) -> bool:
    """Mark the places whose time has come; `table_of(problem)` is its settings' table. Whether any was marked."""
    marked = False
    with store.changing() as found:
        for key, problem in found.items():
            if problem.open:
                found[key] = rules.due(problem, table_of(problem), now)
                marked = marked or found[key] != problem
    return marked


def seen(store: Store, key, since, now):
    with store.changing() as found:
        if key in found:
            found[key] = rules.seen(found[key], since, now)


def visible(store: Store, place) -> list[Problem]:
    return [problem for problem in open_problems(store) if rules.visible(problem, place)]
