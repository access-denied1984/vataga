"""What the daemon, the API and the commands tell the core of a pulled repository.

The core's store is SQLite in WAL mode, so another process writes an event into it while the core runs. A task of a repository whose settings say
`core = "pull"` is told of an answer, a message or a stop by an event; the core makes the task ready, and does the rest.
"""
import time
from pathlib import Path

from vataga.dispatch.adapters.store import HELD_SLOTS, Store
from vataga.dispatch.application.ready import record_event
from vataga.dispatch.application.rows import rows
from vataga.dispatch.domain import serving
from vataga.engine import settings, trackers
from vataga.engine.journal import state_root
from vataga.intake.application.hooks import record_hook
from vataga.intake.start import open_intake

NOW = 0.0       # the `due` of an event of the front door: ready at once, whatever clock the core reads


def core_file(state) -> Path:
    return (Path(state) if state is not None else state_root()) / "core" / "core.db"


def is_pulled(loaded, repository: str) -> bool:
    return bool(repository) and settings.handed_over(loaded, repository) and settings.pulled(loaded, repository)


def alone(loaded) -> bool:
    """Whether no repository of the machine is left to the daemon."""
    served = [name for name in loaded.names("repositories") if settings.handed_over(loaded, name)]
    return serving.alone(served, [name for name in served if settings.pulled(loaded, name)])


def opened(state, loaded) -> Store:
    return Store(core_file(state), ttl=loaded.value("lease.ttl"), keep=loaded.value("core.events_keep"))


def core_held(state, loaded) -> int:
    """The slots the core of this machine holds, as it last recorded them (`Core.record_held`); 0 when it has never run."""
    if not core_file(state).exists():
        return 0
    store = opened(state, loaded)
    try:
        return int(store.meta(HELD_SLOTS) or 0)
    finally:
        store.close()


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


def scopes_of(found) -> list[str]:
    """The scopes of a write (`writes/scopes.py`) that a delivery's concerns come to: what it is about changed."""
    scopes = [f"issue:{number}" for number in (*found.tasks, *found.dependencies)] + [f"epic:{number}" for number in found.epics]
    scopes += [f"pr:{number}" for number in found.prs] + [f"branch:{name}" for name in (*found.branches, *found.targets)]
    if found.targets:
        scopes.append("pushes")
    if found.poll:
        scopes.append("repo")
    return scopes


def hook(state, loaded, repository: str, found, event: str, delivery: str | None, now: float | None = None) -> None:
    """A delivery of a pulled repository, written and not read: what it touched in the cache is stale, and the tasks it names, or that read what
    it touched, are made ready by a `hook` event. A task the core does not know yet is no event of its own: the pass it brings forward finds it."""
    now = time.time() if now is None else now
    intake = open_intake(core_file(state), lambda: now, lambda text: None)
    store = opened(state, loaded)
    try:
        readers = record_hook(intake.store, [trackers.source_name(loaded, repository, port) for port in ("tracker", "host")], scopes_of(found), found.heads, repository)
        known = {reference for reference, *_ in store.refs(repository)}
        named = [f"{repository}#{number}" for number in (*found.tasks, *found.dependencies)]
        body = {"event": event, "delivery": delivery}
        woken = [reference for reference in dict.fromkeys([*named, *readers]) if reference in known]
        for reference in woken:
            record_event(store, "hook", repository, reference, {"due": NOW, **body}, now)
        if not woken:
            record_event(store, "hook", repository, None, body, now)
    finally:
        store.close()
        intake.store.close()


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
