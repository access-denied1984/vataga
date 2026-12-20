"""The journals of every machine as this one holds them (its own and the replicas) and the one a reference is read from."""
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from ..journal import Journal, ReadOnly, state_root
from . import replica
from .store import Lease

NEVER = datetime.min.replace(tzinfo=timezone.utc)


@dataclass(frozen=True)
class Physical:
    machine: str            # "": this machine
    repository: str
    name: str
    root: Path

    @property
    def reference(self):
        return f"{self.repository}#{self.name}"


def physical(state) -> list[Physical]:
    """Every journal of this machine and of the replicas, the notices excluded."""
    state = state if state is not None else state_root()
    return [Physical(machine, repository, name, root)
            for machine, root in replica.roots(state) for repository, name in Journal.all(root)]


def held(state, repository, name) -> list[Physical]:
    """The journals named `name` of `repository` that this machine and the replicas hold: one file looked at in each root, no listing."""
    state = state if state is not None else state_root()
    return [Physical(machine, repository, name, root) for machine, root in replica.roots(state)
            if Journal(repository, name, root).path.is_file()]


def journal_of(physical: Physical) -> Journal:
    kind = ReadOnly if physical.machine else Journal
    return kind(physical.repository, physical.name, physical.root)


def last_at(found: Physical) -> datetime:
    """The time of the last complete entry; `NEVER` for a journal with none. An unreadable journal raises."""
    entries = journal_of(found).listed()
    at = entries[-1].get("at") if entries else None
    return datetime.fromisoformat(at) if at else NEVER


def selected(state, reference, found: list[Physical], lease: Lease | None, local_name: str) -> Physical | None:
    """The journal `reference` is read from: the one of the lease's machine when it exists, else the local one, else the replica
    written last (equal times: the first machine by name). None when no machine holds one."""
    held = {one.machine: one for one in found if one.reference == reference}
    if lease is not None:
        leased = "" if lease.machine == local_name else lease.machine
        if leased in held:
            return held[leased]
    if "" in held:
        return held[""]
    return max((held[machine] for machine in sorted(held)), key=last_at, default=None)       # max keeps the first of equals
