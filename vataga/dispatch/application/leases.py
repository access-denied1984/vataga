"""Taking and renewing leases.

`store` is the core's store (`vataga/dispatch/adapters/store.py`); each grant and each renewal is one transaction of it.
"""
from typing import Callable

from vataga.dispatch.domain.lease import Executor, Generation, Lease, Lost, Ready, Taken, inherit, renew, take


def take_ready(store, executor: Executor, free: dict[str, int], now: float, rank=None,
               may: Callable[[str, set[str]], bool] | None = None, total: int | None = None,
               takes_slot: Callable[[str], bool] | None = None) -> list[Lease]:
    """The ready tasks due by `now`, the earliest first (or in the order `rank` gives the due ones), that the executor may hold: at most
    `free[repository]` of each repository, and `total` of them together. A task for which `takes_slot` says no is taken whatever is free, of the
    repositories `free` names. A task another executor holds, or took in the meantime, is left. A hub whose store was made
    again grants nothing until `grants_after` (decision 4): every runner that holds a lease renews it first. A task `may(reference,
    taken)` refuses, `taken` the leases this call has granted, stays ready."""
    taken: list[Lease] = []
    left = dict(free)
    if now < float(store.meta("grants_after") or 0):
        return taken
    for item in (rank or list)(store.ready(now)):
        if item.repository not in left:
            continue
        slot = takes_slot is None or takes_slot(item.reference)
        if slot and (left[item.repository] <= 0 or total is not None and total <= 0) \
                or may is not None and not may(item.reference, {lease.reference for lease in taken}):
            continue
        with store.transaction() as tx:
            held = tx.lease(item.reference)
            got = take(item.reference, held, executor, now, store.ttl, store.generation(item.reference), again=item.reason == "step ended")
            if not isinstance(got, Taken) or not tx.drop_ready(item.reference):
                continue
            tx.put_lease(got.lease)
        taken.append(got.lease)
        if slot:
            left[item.repository] -= 1
            total = None if total is None else total - 1
    return taken


def return_expired(store, machine: str, now: float) -> list[str]:
    """The leases of other machines than `machine` that expired by `now` are dropped and their tasks are ready again (`lease lost`); the
    executor's own are renewed by itself. Returns the references."""
    returned: list[str] = []
    for found in store.leases():
        if found.executor.machine == machine or found.until > now:
            continue
        repository = found.reference.rpartition("#")[0]
        with store.transaction() as tx:
            held = tx.lease(found.reference)
            if held is None or held.until > now:        # renewed or given back meanwhile
                continue
            tx.drop_lease(found.reference)
            tx.add_event(now, "lease lost", repository, found.reference, {"machine": held.executor.machine}, store.keep)
            tx.put_ready(Ready(found.reference, repository, "lease lost", now, now))
        returned.append(found.reference)
    return returned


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


def inherit_leases(store, executor: Executor) -> None:
    """A restarted runner holds the leases of its machine's earlier epochs at once, each to the end it had."""
    for found in store.leases():
        if found.executor.machine == executor.machine and found.executor != executor:
            with store.transaction() as tx:
                tx.put_lease(inherit(found, executor))
