"""Who holds a task, for a test of what reads it: a lease written into the core's store of a state, or dropped from it."""
from pathlib import Path

from vataga.dispatch.adapters.store import Store
from vataga.dispatch.domain.lease import Executor, Lease


def _opened(state):
    return Store(Path(state) / "core" / "core.db", ttl=120)


def hold(state, reference, machine, term=(1, "alpha"), seq=1):
    """`machine` holds the lease of `reference`, whatever held it; returns the generation."""
    store = _opened(state)
    try:
        with store.transaction() as tx:
            tx.put_lease(Lease(reference, Executor(machine, 1), (*term, seq), 0.0, 10.0 ** 10))          # far off, and still a date the rows can show
    finally:
        store.close()
    return (*term, seq)


def drop(state, reference):
    store = _opened(state)
    try:
        with store.transaction() as tx:
            tx.drop_lease(reference)
    finally:
        store.close()
