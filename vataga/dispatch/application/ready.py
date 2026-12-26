"""Events, ready tasks and the end of a step.

`store` is the core's store (`vataga/dispatch/adapters/store.py`); each use case here is one transaction of it.
"""
from typing import Callable, ContextManager, Iterable, Protocol

from vataga.dispatch.domain.lease import Executor, Generation, Lease, Ready, continues
from vataga.dispatch.domain.ready import (EVENT_KINDS, Read, after, base_moved, blockers_moved, leaves_queue, pause_notices, reads_queue_before_start, records_over,
                                          tell_again, unlisted_to_read, with_repairs, yields_to_a_read)

__all__ = ["Read", "base_moved", "blockers_moved", "found", "hang", "leave_queue", "left_before_start", "pause_notices", "record_event", "records_over", "release", "report_done", "run_ended",
           "settle", "sweep", "take_off", "tell_again", "unlisted_to_read", "with_repairs", "yields_to_a_read"]


class QueueTx(Protocol):
    def live_refs(self, repository: str) -> list[str]: ...
    def ref(self, reference: str) -> tuple | None: ...
    def lease(self, reference: str) -> Lease | None: ...
    def left(self, reference: str) -> bool: ...
    def set_left(self, reference: str, left: bool) -> None: ...
    def drop_ready(self, reference: str) -> bool: ...
    def drop_lease(self, reference: str) -> None: ...
    def drop_hung(self, reference: str) -> None: ...


class QueueStore(Protocol):
    def transaction(self) -> ContextManager[QueueTx]: ...


class ListedNow(Protocol):
    def __call__(self) -> bool:
        """Whether the queue, read now, still lists the task."""


def left_before_start(starts_from: str, listed: ListedNow) -> bool:
    """Whether a task about to be begun left the queue. The queue is read (`listed`) only when the domain says it has to be."""
    return reads_queue_before_start(starts_from) and leaves_queue(listed(), starts_from, False)


def record_event(store, kind: str, repository: str, reference: str | None, body: dict, now: float) -> None:
    """An event, written with the task it makes ready: one row per task, so many events before the task is taken are one step. `body["due"]`
    is when the task is due (else now). With no reference, a `settings` event makes every task of the repository ready; any other event of no
    task (a list changed) is only kept, for a discovery pass to read. A task that left the queue (`leave_queue`) is made ready by no event."""
    if kind not in EVENT_KINDS:
        raise ValueError(f"{kind!r} is not a kind of event (known: {', '.join(EVENT_KINDS)})")
    with store.transaction() as tx:
        tx.add_event(now, kind, repository, reference, body, store.keep)
        if reference is not None:
            if not tx.left(reference):
                tx.put_ready(Ready(reference, repository, kind, now, body.get("due", now)))
        elif kind == "settings":
            for found in tx.live_refs(repository):
                if not tx.left(found):
                    tx.put_ready(Ready(found, repository, kind, now, now))


def found(store, repository: str, items: Iterable[tuple[str, str, bool]], now: float, titles: dict[str, str] | None = None) -> list[str]:
    """What a discovery pass of `repository` found, `(reference, workflow, changed)`: a reference not known yet, or whose version changed, is
    ready by a `read` event (a reference whose round ended and is found changed begins a new one), and so is one that is back in the queue it left;
    the rest stays as it is. `titles`: the title each
    reference was listed with, kept in its event for the API's rows. Returns the references made ready."""
    readied = []
    with store.transaction() as tx:
        for reference, workflow, changed in items:
            known = tx.ref(reference)
            if known is not None and not changed and not tx.left(reference):
                continue
            tx.set_left(reference, False)
            tx.add_event(now, "read", repository, reference, {"workflow": workflow, **({"title": titles[reference]} if titles and titles.get(reference) else {})}, store.keep)
            tx.put_ref(reference, repository, workflow, False)
            tx.put_ready(Ready(reference, repository, "read", now, now))
            readied.append(reference)
    return readied


def leave_queue(store: QueueStore, repository: str, listed: set[str], starts_from: Callable[[str], str],
                begun: Callable[[str], bool]) -> list[str]:
    """A pass of `repository` listed `listed`. A task that left the queue before it was begun (`domain.ready.leaves_queue`; `starts_from(workflow)`
    is its workflow's source; a leased task, or one for which `begun(reference)` holds, was begun) is not ready until a pass finds it again
    (`found`). Returns those that left now."""
    left = []
    with store.transaction() as tx:
        for reference in tx.live_refs(repository):
            if tx.left(reference) or not leaves_queue(reference in listed, starts_from(tx.ref(reference)[0]),
                                                      tx.lease(reference) is not None or begun(reference)):
                continue
            tx.set_left(reference, True)
            tx.drop_ready(reference)
            left.append(reference)
    return left


def take_off(store: QueueStore, reference: str) -> None:
    """A leased task found to have left the queue before it was begun: let go, and ready only once a pass finds it again (`found`)."""
    with store.transaction() as tx:
        tx.set_left(reference, True)
        tx.drop_ready(reference)
        tx.drop_lease(reference)
        tx.drop_hung(reference)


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
    found = after(type(outcome.decision).__name__.lower(), outcome.result, outcome.more, outcome.retry_at, outcome.retry, outcome.note, now, running, next_pass,
                  outcome.tokens or 1)
    with store.transaction() as tx:
        _apply(tx, lease.reference, found, now)


def report_done(store, executor: Executor, reference: str, generation: Generation, decision: str, result: str | None, more: bool,
                retry_at: float | None, retry: bool, note: str, now: float, running: int = 0) -> bool:
    """The outcome of a step another process made under its lease; False, and nothing applied, when the lease is not the executor's any more."""
    found = after(decision, result, more, retry_at, retry, note, now, running, None)
    with store.transaction() as tx:
        held = tx.lease(reference)
        if held is None or not continues(held.executor, executor) or held.generation != generation:
            return False
        _apply(tx, reference, found, now)
    return True


def _apply(tx, reference: str, found, now: float) -> None:
    tx.drop_hung(reference)
    if found.ended:
        tx.set_ended(reference, True)
    if not found.keep:
        tx.drop_lease(reference)
    if found.due is not None:
        tx.put_ready(Ready(reference, reference.rpartition("#")[0], found.reason, now, found.due))


def hang(store, lease: Lease, node: str, now: float) -> None:
    """A step ran longer than `core.step_timeout` (decision 6): its thread is hung. The lease stays, so no other executor takes the task;
    the executor frees the step's slot and tells the owner."""
    with store.transaction() as tx:
        tx.put_hung(lease.reference, node, now)


def release(store, repository: str) -> None:
    """The repository is taken back by the daemon: its leases, its ready tasks and its references leave the store."""
    with store.transaction() as tx:
        for table in ("leases", "ready", "held", "refs", "hung"):
            tx.db.execute(f"DELETE FROM {table} WHERE reference LIKE ? ESCAPE '\\'", (repository.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "#%",))
        for reference in [row[0] for row in tx.db.execute("SELECT substr(key, 6) FROM meta WHERE key LIKE 'left:%'")]:
            if reference.rpartition("#")[0] == repository:
                tx.set_left(reference, False)


def sweep(store, repository: str, begun, now: float) -> list[str]:
    """The safety sweep (decision 3): every task of `repository` whose round has not ended and for which `begun(reference)` holds is ready at
    once, as by a `retry` event. Returns the references made ready."""
    swept = []
    with store.transaction() as tx:
        for reference in tx.live_refs(repository):
            if begun(reference):
                tx.add_event(now, "retry", repository, reference, {"sweep": True}, store.keep)
                tx.put_ready(Ready(reference, repository, "retry", now, now))
                swept.append(reference)
    return swept
