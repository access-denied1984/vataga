"""The facts of the tasks of the pulled repositories, for the task list: `<state>/core/facts.json`.

A step of the core notes the facts it read, and its discovery pass reads, through its cache and so within each source's budget, those of the tasks
the sources no longer list. They are kept in the encoding of `engine.store`; the API of the core's door reads the file (`Daemon.facts`).
"""
import threading
from dataclasses import replace
from pathlib import Path

from vataga.dispatch.adapters.front import core_file
from vataga.engine import run, store
from vataga.engine.journal import Journal, state_root

WRITING = threading.Lock()      # the passes of the repositories run side by side and share the file


def path_of(state) -> Path:
    return core_file(state if state is not None else state_root()).parent / store.FILE


def load(state) -> dict:
    """`{reference: store.Entry}`; empty when the core has read none."""
    return store.load(state, path=path_of(state)).references


def save(state, references: dict) -> None:
    kept = store.load(state, path=path_of(state))
    store.save(state, replace(kept, references=references), path=path_of(state))


def stored(state) -> store.Stored:
    """What a command with no process to ask lists from: the daemon's file, with the core's facts and queues over it."""
    kept, core = store.load(state), store.load(state, path=path_of(state))
    return replace(kept, references={**kept.references, **core.references}, queues={**kept.queues, **core.queues})


def queues(state) -> dict:
    """`{repository: store.QueueTree}`: the queues as the passes of the core last read them."""
    return store.load(state, path=path_of(state)).queues


def record_queue(state, repository: str, tree) -> None:
    """Keep the queue a pass read: the API shows from it what is not in the order and what the order's names resolve to."""
    with WRITING:
        kept = store.load(state, path=path_of(state))
        store.save(state, replace(kept, queues={**kept.queues, repository: tree}), path=path_of(state))


def entry_of(engine, ref, found, now: float, before=None) -> store.Entry:
    """The entry of the facts `found`: the PR is asked for only when the facts name one; the one read `before` stays when it cannot be now."""
    pr = before.pr if before is not None else None
    if found.pr:
        try:
            pr = run.pr_of(engine, ref, run.works_on_of(engine, ref).branch(engine, found))
        except Exception:       # the facts are kept without it
            pass
    return store.Entry(found, pr, now)


def note(state, engine, ref, found, now: float) -> None:
    """A step read the facts `found` of `ref`: the list shows them, with no read of its own."""
    with WRITING:
        kept = load(state)
        kept[ref.text()] = entry_of(engine, ref, found, now, kept.get(ref.text()))
        save(state, kept)


def read_one(engine, ref, now: float) -> store.Entry:
    quiet = replace(engine, noted=None)
    found = run.read(quiet, ref, Journal(ref.repository, ref.name(), engine.state).read())
    return entry_of(quiet, ref, found, now)


def record(state, engine, refs, now: float, log) -> None:
    """Read the facts of `refs` and keep them. One that cannot be read now keeps what was read before."""
    read = {}
    for ref in refs:
        try:
            read[ref.text()] = read_one(engine, ref, now)
        except (run.NeedsFacts, run.RateLimited):       # the source is asked when it may be: a later pass reads it
            continue
        except Exception as error:      # one task must not end the pass
            log(f"core: {ref.text()}: the facts are not read: {error}")
    if not read:
        return
    with WRITING:
        save(state, {**load(state), **read})
