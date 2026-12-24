"""Changing the problems of the store; the rules are `vataga/dispatch/domain/problems.py`."""
from typing import ContextManager, Protocol

from vataga.dispatch.domain import problems as rules
from vataga.dispatch.domain.problems import Problem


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


def answered(store: Store, key, now):
    with store.changing() as found:
        if key in found:
            found[key] = rules.answered(found[key], now)


def open_problems(store: Store) -> list[Problem]:
    """The open problems, the earliest first."""
    return sorted((problem for problem in store.read().values() if problem.open), key=lambda problem: (problem.since, problem.key))
