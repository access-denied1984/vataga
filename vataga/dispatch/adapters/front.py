"""What the daemon, the API and the commands tell the core of a pulled repository (`docs/adr/0015-work-is-pulled-under-a-lease.md` decision 2).

The core's store is SQLite in WAL mode, so another process writes an event into it while the core runs. A task of a repository whose settings say
`core = "pull"` is told of an answer, a message or a stop by an event; the core makes the task ready, and does the rest.
"""
import time
from pathlib import Path

from vataga.dispatch.adapters.store import Store
from vataga.dispatch.application.ready import record_event
from vataga.dispatch.application.rows import rows
from vataga.engine import settings
from vataga.engine.journal import state_root

NOW = 0.0       # the `due` of an event of the front door: ready at once, whatever clock the core reads


def core_file(state) -> Path:
    return (Path(state) if state is not None else state_root()) / "core" / "core.db"


def is_pulled(loaded, repository: str) -> bool:
    return bool(repository) and settings.handed_over(loaded, repository) and settings.pulled(loaded, repository)


def opened(state, loaded) -> Store:
    return Store(core_file(state), ttl=loaded.value("lease.ttl"), keep=loaded.value("core.events_keep"))


def tell(state, loaded, kind: str, reference: str, body: dict | None = None, now: float | None = None) -> bool:
    """Write the event `kind` of the task `reference` into the core's store when its repository is pulled; False (nothing written) when it is not,
    so the caller does what it does for a repository the daemon serves."""
    repository = reference.rpartition("#")[0]
    if not is_pulled(loaded, repository):
        return False
    store = opened(state, loaded)
    try:
        record_event(store, kind, repository, reference, {"due": NOW, **(body or {})}, time.time() if now is None else now)
    finally:
        store.close()
    return True


def holds(state, loaded, repositories, now: float, machine: str = "") -> dict:
    """`{reference: Row}` of every task of the pulled `repositories` the core's store knows (`dispatch.application.rows`); empty when the core has
    never run."""
    found = {}
    if not repositories or not core_file(state).exists():
        return found
    store = opened(state, loaded)
    try:
        for repository in repositories:
            found.update({row.reference: row for row in rows(store, repository, now, machine)})
    finally:
        store.close()
    return found
