"""The rules of a lease: who may hold a task, and for how long."""
from dataclasses import dataclass, replace
from typing import Callable, NamedTuple

Generation = tuple[int, str, int]       # NO_GENERATION off a hub; else (term number, term name, seq)


@dataclass(frozen=True)
class Executor:
    machine: str
    epoch: int


@dataclass(frozen=True)
class Lease:
    reference: str
    executor: Executor
    generation: Generation
    since: float
    until: float


@dataclass(frozen=True)
class Ready:
    reference: str
    repository: str
    reason: str
    since: float
    due: float


class Taken(NamedTuple):
    lease: Lease


class Busy(NamedTuple):
    holder: Executor                    # another executor holds a live lease


class Lost(NamedTuple):
    reference: str
    holder: Executor | None             # a renewal of a lease given away (or dropped)


def continues(held: Executor, executor: Executor) -> bool:
    """The executor is the holder, or a later epoch of the holder's machine (its core started again)."""
    return held.machine == executor.machine and held.epoch <= executor.epoch


def kept_for(prefer: list[str], asker: str, free: Callable[[str], bool]) -> str | None:
    """The machine a ready task is kept for: the first of `prefer` ahead of the asker that is free; None when the asker may take it."""
    ahead = prefer[:prefer.index(asker)] if asker in prefer else prefer
    return next((name for name in ahead if free(name)), None)


def call_timeout(request_timeout: int, ttls: list[int]) -> float:
    """How long a runner waits for one call of its hub. A hub that stalls holds a turn for at most three calls (`done`, whose first
    failure ends the reports, `renew`, `take`): a quarter of the shortest lease, under the third after which it is renewed."""
    return min(request_timeout, min(ttls) / 12)


def inherit(held: Lease, executor: Executor) -> Lease:
    """A runner's later epoch holds its earlier lease on, to the same end: only its hub extends a lease."""
    return replace(held, executor=executor)


def take(reference: str, held: Lease | None, executor: Executor, now: float, ttl: int, generation: Generation, again: bool = False) -> Taken | Busy:
    """A live lease of another machine, or of this executor itself, is Busy; none, an expired one, or one of the same
    machine's earlier epoch is taken. With `again` (another branch of the task is to be started while an agent of it runs) the executor takes
    its own live lease again, at the generation that agent writes under."""
    if again and held is not None and held.executor == executor and held.until > now:
        return Taken(Lease(reference, executor, held.generation, held.since, now + ttl))
    if held is not None and held.until > now and not (continues(held.executor, executor) and held.executor != executor):
        return Busy(held.executor)
    return Taken(Lease(reference, executor, generation, now, now + ttl))


def renew(reference: str, held: Lease | None, executor: Executor, generation: Generation, now: float, ttl: int,
          newest: Generation) -> Taken | Lost:
    """The holder (or its machine's later epoch) with the lease's generation renews, expired or not while nobody took it.
    With no lease in the store, the generation that is the newest known for the task puts it back."""
    if held is None:
        if generation == newest:
            return Taken(Lease(reference, executor, generation, now, now + ttl))
        return Lost(reference, None)
    if continues(held.executor, executor) and held.generation == generation:
        return Taken(replace(held, executor=executor, until=now + ttl))
    return Lost(reference, held.executor)
