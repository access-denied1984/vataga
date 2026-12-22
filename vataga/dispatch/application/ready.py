"""Events, ready tasks and the end of a step (`docs/adr/0015-work-is-pulled-under-a-lease.md` decisions 4 to 6).

`store` is the core's store (`vataga/dispatch/adapters/store.py`); each use case here is one transaction of it.
"""
from typing import Iterable

from vataga.dispatch.domain.lease import Lease, Ready
from vataga.dispatch.domain.ready import EVENT_KINDS, after, ended


def record_event(store, kind: str, repository: str, reference: str | None, body: dict, now: float) -> None:
    """An event, written with the task it makes ready: one row per task, so many events before the task is taken are one step. `body["due"]`
    is when the task is due (else now). With no reference, a `settings` event makes every task of the repository ready; any other event of no
    task (a list changed) is only kept, for a discovery pass to read."""
    if kind not in EVENT_KINDS:
        raise ValueError(f"{kind!r} is not a kind of event (known: {', '.join(EVENT_KINDS)})")
    with store.transaction() as tx:
        tx.add_event(now, kind, repository, reference, body, store.keep)
        if reference is not None:
            tx.put_ready(Ready(reference, repository, kind, now, body.get("due", now)))
        elif kind == "settings":
            for found in tx.live_refs(repository):
                tx.put_ready(Ready(found, repository, kind, now, now))


def found(store, repository: str, items: Iterable[tuple[str, str, bool]], now: float) -> list[str]:
    """What a discovery pass of `repository` found, `(reference, workflow, changed)`: a reference not known yet, or whose version changed, is
    ready by a `read` event (a reference whose round ended and is found changed begins a new one); the rest stays as it is. Returns the
    references made ready."""
    readied = []
    with store.transaction() as tx:
        for reference, workflow, changed in items:
            known = tx.ref(reference)
            if known is not None and not changed:
                continue
            tx.add_event(now, "read", repository, reference, {"workflow": workflow}, store.keep)
            tx.put_ref(reference, repository, workflow, False)
            tx.put_ready(Ready(reference, repository, "read", now, now))
            readied.append(reference)
    return readied


def run_ended(store, reference: str, now: float) -> None:
    """A run of a task the executor holds ended (decision 7): the lease is let go, so the task can be taken, and the task is ready for the step
    that records the run."""
    with store.transaction() as tx:
        tx.add_event(now, "run ended", reference.rpartition("#")[0], reference, {}, store.keep)
        tx.drop_lease(reference)
        tx.put_ready(Ready(reference, reference.rpartition("#")[0], "run ended", now, now))


def settle(store, lease: Lease, outcome, now: float, running: int = 0, next_pass: float | None = None) -> None:
    """Apply the outcome of a step in one transaction (decisions 5 and 6): the lease is released unless a run of the task goes on (`running`),
    the task is ready again (another branch, a next step) or due at `retry_at`, or at `next_pass` when only the next read may end its wait;
    a step that was hung is no longer."""
    found = after(type(outcome.decision).__name__.lower(), outcome.result, outcome.more, outcome.retry_at, outcome.retry, outcome.note, now, running, next_pass)
    with store.transaction() as tx:
        tx.drop_hung(lease.reference)
        if found.ended:
            tx.set_ended(lease.reference, True)
        if not found.keep:
            tx.drop_lease(lease.reference)
        if found.due is not None:
            tx.put_ready(Ready(lease.reference, lease.reference.rpartition("#")[0], found.reason, now, found.due))


def hang(store, lease: Lease, node: str, now: float) -> None:
    """A step ran longer than `core.step_timeout` (decision 6): its thread is hung. The lease stays, so no other executor takes the task;
    the executor frees the step's slot and tells the owner."""
    with store.transaction() as tx:
        tx.put_hung(lease.reference, node, now)


def release(store, repository: str) -> None:
    """The repository is taken back by the daemon: its leases, its ready tasks and its references leave the store."""
    with store.transaction() as tx:
        for table in ("leases", "ready", "refs", "hung"):
            tx.db.execute(f"DELETE FROM {table} WHERE reference LIKE ? ESCAPE '\\'", (repository.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "#%",))


def restore(store, journals: Iterable[tuple[str, list[dict]]], hub: bool, now: float) -> int:
    """Make the store again from the journals of the pulled repositories (decision 4): every reference is known, and each whose round has not
    ended is ready. A hub grants no lease for `lease.ttl` seconds, so a runner that holds one renews it first. Returns how many are ready."""
    count = 0
    with store.transaction() as tx:
        for reference, entries in journals:
            repository = reference.rpartition("#")[0]
            done = ended(entries)
            tx.put_ref(reference, repository, next((e["workflow"] for e in entries[:1] if "workflow" in e), ""), done)
            if not done:
                tx.put_ready(Ready(reference, repository, "settings", now, now))
                count += 1
        tx.db.execute("INSERT INTO meta VALUES ('restored', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (repr(now),))
        if hub:
            tx.db.execute("INSERT INTO meta VALUES ('grants_after', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (repr(now + store.ttl),))
    return count
