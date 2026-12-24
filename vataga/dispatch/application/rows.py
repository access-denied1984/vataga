"""What the API shows of the tasks of a pulled repository (Contract, "Why a task waits").

`store` is the core's store (`vataga/dispatch/adapters/store.py`). The rows are read in one look: nothing is written, and no outside call is made.
"""
from dataclasses import dataclass
from datetime import datetime
from typing import Iterable

from vataga.dispatch.domain.lease import Lease


@dataclass(frozen=True)
class Row:
    reference: str
    hold: str                       # "" when none
    ready_since: float | None
    lease: Lease | None
    title: str = ""                 # the title the discovery pass found it with, "" when it was not read


def clock_of(moment: float) -> str:
    return f"{datetime.fromtimestamp(moment):%H:%M}"


def rows(store, repository: str, now: float, machine: str = "") -> list[Row]:
    """A row for each task of `repository` the store holds whose round has not ended, or that is ready or leased. The hold of a task: its hung step,
    else the lease another machine than `machine` holds, else its readiness when no executor has taken it yet (a task due later has none): why no machine could run it, else no free slot."""
    prefix = f"{repository}#"
    ready = {item.reference: item for item in store.ready() if item.reference.startswith(prefix)}
    leases = {lease.reference: lease for lease in store.leases() if lease.reference.startswith(prefix)}
    hung = {reference: found for reference, found in store.hung().items() if reference.startswith(prefix)}
    titles = {}
    for _id, _at, _kind, reference, found, body in store.events(kind="read"):
        if found == repository and body.get("title"):
            titles[reference] = body["title"]
    live = {reference for reference, _repository, _workflow, ended in store.refs(repository) if not ended}
    return [row_of(reference, ready.get(reference), leases.get(reference), hung.get(reference), titles.get(reference, ""), now, machine,
                   store.meta(f"wait:{reference}") or "")
            for reference in sorted(live | ready.keys() | leases.keys())]


def row_of(reference: str, ready, lease, hung, title: str, now: float, machine: str, waits: str = "") -> Row:
    if hung is not None:
        hold = f"step {hung[0]} hung since {clock_of(hung[1])}"
    elif lease is not None and lease.executor.machine != machine:
        hold = f"leased to {lease.executor.machine} until {clock_of(lease.until)}"
    elif ready is not None and lease is None and ready.due <= now:
        hold = waits or f"ready since {clock_of(ready.since)}: no free slot"
    else:
        hold = ""
    return Row(reference, hold, ready.since if ready is not None else None, lease, title)


def holds(found: Iterable[Row]) -> dict[str, str]:
    """`{reference: hold}` of the rows that have one."""
    return {row.reference: row.hold for row in found if row.hold}
