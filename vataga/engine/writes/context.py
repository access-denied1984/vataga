"""What the current outside write belongs to (T11): the reference, its generation, the step and the write's ordinal in it.

`run.step` opens `using` around the step it executes; a write made outside any `using` is taskless: no reference and a step of its own.
"""
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Callable

NO_GENERATION = (0, "", 0)
_CURRENT = ContextVar("vataga_write_context", default=None)     # [reference, generation, step, the next ordinal]
_source = None


@contextmanager
def using(reference: str | None, generation, step: str):
    """The writes made inside belong to `step` of `reference`; their ordinals count from 0."""
    token = _CURRENT.set([reference, tuple(generation), step, 0])
    try:
        yield
    finally:
        _CURRENT.reset(token)


def current() -> tuple[str | None, tuple[int, str, int], str]:
    """`(reference, generation, step)`; outside any `using`, a new step at each call."""
    found = _CURRENT.get()
    return (None, NO_GENERATION, uuid.uuid4().hex) if found is None else (found[0], found[1], found[2])


def next_ordinal() -> int:
    """The number of this write among those of its step. A step that skips a write it finds made already calls this too, so that the
    writes after it keep their numbers on a replay."""
    found = _CURRENT.get()
    if found is None:
        return 0
    found[3] += 1
    return found[3] - 1


def set_generation_source(fn: Callable[[str], tuple[int, str, int]] | None) -> None:
    """Where the generation of a reference is read from, for the whole process; None: the constant `NO_GENERATION`."""
    global _source
    _source = fn


def generation_of(reference: str) -> tuple[int, str, int]:
    return NO_GENERATION if _source is None else tuple(_source(reference))
