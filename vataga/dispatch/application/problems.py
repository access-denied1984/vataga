"""The use cases over the store of problems; the rules are `vataga/dispatch/domain/problems.py`, whose names other code takes from here."""
from typing import ContextManager, Protocol

from vataga.dispatch.domain import problems as rules
from vataga.dispatch.domain.problems import LOGIN, PLACES, Problem, may_ask, reason_of

__all__ = ["LOGIN", "PLACES", "Problem", "Store", "answered", "counts_from", "leave", "may_ask", "open_problems", "passed", "reason_of", "seen", "show",
           "visible", "wait"]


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


def leave(store: Store, ref, now):
    with store.changing() as found:
        for key, problem in found.items():
            found[key] = rules.left(problem, ref, now)


def passed(store: Store, ref, now):
    """A step of `ref` has got through."""
    with store.changing() as found:
        for key, problem in found.items():
            found[key] = rules.passed(problem, ref, now)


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
