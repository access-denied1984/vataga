"""Which known finding covers a place (docs/adr/0014-a-finding-is-entered-once-per-place.md, decisions 2 and 3)."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Known:
    """A finding of the repository at the same place, as a cover."""
    reference: str
    open: bool                      # no `ended` after the last restart
    open_task: bool                 # ended with an open task filed or named
    stopped: bool = False           # its last round ended by the owner's stop
    digest: str | None = None       # of its place on the target when it was entered


def cover(digest_now: str | None, known: list[Known], for_engine_test: bool = False) -> Known | None:
    """The first of `known` that is open, or has an open task, or (unless the finding is the engine's own for a test) was stopped while the
    place on the target is as it was: its digest and the digest now both set and equal."""
    for one in known:
        if one.open or one.open_task:
            return one
        if not for_engine_test and one.stopped and one.digest is not None and one.digest == digest_now:
            return one
    return None
