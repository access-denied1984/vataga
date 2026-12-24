"""Taking and renewing leases.

`store` is the core's store (`vataga/dispatch/adapters/store.py`); each grant and each renewal is one transaction of it.
"""
from typing import Callable

from vataga.dispatch.domain.lease import Executor, Generation, Lease, Lost, Taken, renew, take


def take_ready(store, executor: Executor, free: dict[str, int], now: float, rank=None, may=None) -> list[Lease]:
    """The ready tasks due by `now`, the earliest first (or in the order `rank` gives the due ones), that the executor may hold: at most
    `free[repository]` of each repository. A task another executor holds, or took in the meantime, is left. A hub whose store was made
    again grants nothing until `grants_after` (decision 4): every runner that holds a lease renews it first. A task `may(reference,
    taken)` refuses, `taken` the leases this call has granted, stays ready."""
    taken: list[Lease] = []
    left = dict(free)
    if now < float(store.meta("grants_after") or 0):
        return taken
    for item in (rank or list)(store.ready(now)):
        if left.get(item.repository, 0) <= 0 or may and not may(item.reference, {lease.reference for lease in taken}):
            continue
        with store.transaction() as tx:
            held = tx.lease(item.reference)
            got = take(item.reference, held, executor, now, store.ttl, store.generation(item.reference))
            if not isinstance(got, Taken) or not tx.drop_ready(item.reference):
                continue
            tx.put_lease(got.lease)
        taken.append(got.lease)
        left[item.repository] -= 1
    return taken


def renew_leases(store, executor: Executor, held: list[tuple[str, Generation]], newest: Callable[[str], Generation],
                 now: float) -> list[Lost]:
    """Renews each lease of `held` (reference, generation); returns those the executor lost. A restarted core holds
    the leases of its machine's earlier epochs at once, this way."""
    lost: list[Lost] = []
    for reference, generation in held:
        with store.transaction() as tx:
            got = renew(reference, tx.lease(reference), executor, generation, now, store.ttl, newest(reference))
            if isinstance(got, Taken):
                tx.put_lease(got.lease)
            else:
                lost.append(got)
    return lost
