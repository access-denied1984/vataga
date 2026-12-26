"""What the current outside write belongs to (T11): the reference, its generation, the step and the write's ordinal in it.

`run.step` opens `using` around the step it executes; a write made outside any `using` is taskless: no reference and a step of its own.
"""
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Callable

NO_GENERATION = (0, "", 0)
_CURRENT = ContextVar("vataga_write_context", default=None)     # [reference, generation, step, the next ordinal, [whether a write was sent]]
_source = None


@contextmanager
def using(reference: str | None, generation, step: str, sent=None):
    """The writes made inside belong to `step` of `reference`; their ordinals count from 0. `sent`: the cell that holds whether a write of the
    step was sent (an item of a step shares its step's)."""
    token = _CURRENT.set([reference, tuple(generation), step, 0, [False] if sent is None else sent])
    try:
        yield
    finally:
        _CURRENT.reset(token)


def current() -> tuple[str | None, tuple[int, str, int], str]:
    """`(reference, generation, step)`; outside any `using`, a new step at each call."""
    found = _CURRENT.get()
    return (None, NO_GENERATION, uuid.uuid4().hex) if found is None else (found[0], found[1], found[2])


@contextmanager
def item(name):
    """The writes made inside are those of the item `name` of the step, counted from 0. A step that writes item by item names each
    write this way: a replay that skips one (made already, or a read before it failed) leaves the ids of the others as they were.
    Outside any `using` there is nothing to name."""
    found = _CURRENT.get()
    if found is None:
        yield
        return
    with using(found[0], found[1], f"{found[2]}#{name}", found[4]):
        yield


def next_ordinal() -> int:
    """The number of this write among those of its step, or of its item."""
    found = _CURRENT.get()
    if found is None:
        return 0
    found[3] += 1
    return found[3] - 1


def set_generation_source(fn: Callable[[str], tuple[int, str, int]] | None) -> None:
    """Where the generation of a reference is read from, for the whole process; None: the constant `NO_GENERATION`."""
    global _source
    _source = fn


def fallback_generation_source(fn: Callable[[str], tuple[int, str, int]]) -> None:
    """Use a saved-state source only when no live fleet source is installed."""
    global _source
    if _source is None:
        _source = fn


def generation_of(reference: str) -> tuple[int, str, int]:
    return NO_GENERATION if _source is None else tuple(_source(reference))


def mark_sent() -> None:
    """The gate granted a write of the current step and is about to send it."""
    found = _CURRENT.get()
    if found is not None:
        found[4][0] = True


def sent() -> bool:
    """Whether a write of the current step was granted and sent: from then on the step reads the source, not the cache."""
    found = _CURRENT.get()
    return found is not None and found[4][0]


_BY_PLACE = ContextVar("vataga_write_by_place", default=False)


@contextmanager
def by_place():
    """The writes made inside are known by their place (the step and the ordinal) and not by their text: the same write made again
    with another text is the one that was made already. For a text made of facts that change."""
    token = _BY_PLACE.set(True)
    try:
        yield
    finally:
        _BY_PLACE.reset(token)


def placed() -> bool:
    """Whether the write being made is inside `by_place`."""
    return _BY_PLACE.get()


_SCOPES = ContextVar("vataga_write_scopes", default=None)


@contextmanager
def collecting():
    """The scopes of the writes the gate admits inside are gathered: the list it yields (`touch`)."""
    found: list[str] = []
    token = _SCOPES.set(found)
    try:
        yield found
    finally:
        _SCOPES.reset(token)


def touch(scopes) -> None:
    """The gate computed `scopes` for a write it is about to admit: whoever is `collecting` learns what the write touches."""
    found = _SCOPES.get()
    if found is not None:
        found.extend(scopes)


_CALL = ContextVar("vataga_write_call", default=None)      # [the requests of the current gated call that changed something]


@contextmanager
def calling():
    """A gated call and the reads the gate makes for it begin: every request made inside is a write's, whatever its HTTP method."""
    token = _CALL.set([0])
    try:
        yield
    finally:
        _CALL.reset(token)


def writing() -> bool:
    """Whether the request being made belongs to a gated write: the meter spends it as a write."""
    return _CALL.get() is not None


def count_change() -> None:
    """The meter let through a request of the current gated call that changes something (not a read, not a `GET`)."""
    found = _CALL.get()
    if found is not None:
        found[0] += 1


def uncount_change() -> None:
    """A counted request of the current gated call turned out to have written nothing."""
    found = _CALL.get()
    if found is not None:
        found[0] -= 1


def call_changes() -> int:
    """How many requests that change something the meter let through in the current gated call: above 0, part of the write may be done."""
    found = _CALL.get()
    return 0 if found is None else found[0]

_AGE = ContextVar("vataga_read_age", default=None)


@contextmanager
def at_most(seconds: float):
    """A read of `Cached` inside that finds an entry older than `seconds` reads the source itself."""
    token = _AGE.set(seconds)
    try:
        yield
    finally:
        _AGE.reset(token)


def age_limit() -> float | None:
    """The `at_most` the current read is made inside, else None."""
    return _AGE.get()
