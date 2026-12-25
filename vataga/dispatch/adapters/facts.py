"""The facts of the tasks of the pulled repositories, for the task list: `<state>/core/facts.json`.

A step of the core notes the facts it read, and its discovery pass reads, through its cache and so within each source's budget, those of the tasks
the sources no longer list. The passes keep the queue they read, the snapshots of its epics and when each task was first listed too. All is
kept in the encoding of `engine.store`; the API of the core's door reads the file (`Daemon.facts`, `epics_stored`, `listed`).
"""
import threading
from dataclasses import replace
from pathlib import Path

from vataga.dispatch.adapters.front import core_file
from vataga.engine import queue_tree, run, store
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
    """What a command with no process to ask lists from: the daemon's file, with what the core keeps over it."""
    kept, core = store.load(state), store.load(state, path=path_of(state))
    return replace(kept, references={**kept.references, **core.references}, queues={**kept.queues, **core.queues},
                   epics={**kept.epics, **core.epics}, tasks={**kept.tasks, **core.tasks})


def epics(state) -> dict:
    """`{reference of an epic: store.EpicEntry}` as the passes of the core keep them."""
    return store.load(state, path=path_of(state)).epics


def listed(state) -> dict:
    """`{reference: store.Listed}` as the passes of the core keep them."""
    return store.load(state, path=path_of(state)).tasks


def epic_entry(tree, node, id, before, stamp: str) -> store.EpicEntry:
    """The snapshot of the epic `node` of `tree`: its members as the tree holds them (a member the tree lacks is left out), `first_read`
    and each `first_seen` kept from the snapshot `before`, `read_at` the time of the tree's read. `stamp` is now."""
    seen = before.members if before is not None else {}
    numbers = [n for n in node.members if n in tree.nodes]
    members = {n: store.Member(tree.nodes[n].state, tree.nodes[n].title, seen[n].first_seen if n in seen else stamp) for n in sorted(numbers)}
    return store.EpicEntry(id, node.title, members, tuple(queue_tree.dependency_order(tree, numbers)), tree.read_at,
                           before.first_read if before is not None else stamp)


def listed_entry(task, before, stamp: str) -> store.Listed:
    """What a list or an epic read showed of `task`: `first_listed` stays that of `before`, `last_listed` moves with each read."""
    return store.Listed(task.title, tuple(task.labels), task.created, before.first_listed if before is not None else stamp, stamp)


def record_listed(state, repository: str, marks: dict, tasks: dict, stamp: str) -> None:
    """Keep what a pass of `repository` showed: the snapshot of each epic of `marks` (`{reference: (the tracker's id, mark)}`) from the
    tree it kept, and each task of `tasks` (`{reference: Task}`). What the daemon's file holds of the repository is taken over first, so
    that no `first_read`, `first_seen` or `first_listed` is lost."""
    with WRITING:
        kept = store.load(state, path=path_of(state))
        old = store.load(state)
        mine = lambda found: {reference: entry for reference, entry in found.items() if reference.rpartition("#")[0] == repository}
        snapshots, known = {**mine(old.epics), **kept.epics}, {**mine(old.tasks), **kept.tasks}
        tree = kept.queues.get(repository)
        for reference, (id, _) in marks.items():
            node = tree.nodes.get(queue_tree.key(id)) if tree is not None else None
            if node is not None and node.epic:
                snapshots[reference] = epic_entry(tree, node, id, snapshots.get(reference), stamp)
        for reference, task in tasks.items():
            known[reference] = listed_entry(task, known.get(reference), stamp)
        store.save(state, replace(kept, epics=snapshots, tasks=known), path=path_of(state))


def close_in_tree(state, repository: str, number: int, stamp: str) -> None:
    """A step closed task `number`: it closes in the kept tree of `repository`, which the snapshots of its epics follow. Nothing is read."""
    with WRITING:
        kept = store.load(state, path=path_of(state))
        tree = kept.queues.get(repository)
        if tree is None or number not in tree.nodes:
            return
        tree, _ = queue_tree.closed(tree, number)
        snapshots = dict(kept.epics)
        for reference, entry in kept.epics.items():
            node = tree.nodes.get(queue_tree.key(entry.id)) if reference.rpartition("#")[0] == repository else None
            if node is not None and node.epic:
                snapshots[reference] = epic_entry(tree, node, entry.id, entry, stamp)
        store.save(state, replace(kept, queues={**kept.queues, repository: tree}, epics=snapshots), path=path_of(state))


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
