"""Migrations of the open journals: what a change of names leaves in a round already begun is mapped by entries appended to it.

Journals are append-only (the fleet replicates them by byte offset), so a migration never rewrites one. `MIGRATIONS` maps a migration's id
to the function that migrates one journal and says whether it changed it; `run` applies each to the repository's journals once, and marks
it done in journal 0. A journal of another machine (a replica) is its owner's to migrate."""
from typing import Callable

from . import inbox, pin
from .entries import RENAMED
from .journal import NOTICES, Journal
from .scheme import digest, from_body

DONE = "migrated"       # the key of the marker in journal 0


def rename_role(journal: Journal, old: str, new: str) -> bool:
    """When the pin of the open round names the role `old`: the mapping entry, then the same scheme with the role named `new`. Node ids
    stay, so the recorded path and the open questions hold. The mapping goes first: a crash between the two is run again."""
    pinned = pin.pin_of(journal.read())
    if pinned is None or not any(node.get("role") == old for node in pinned["body"]["nodes"].values()):
        return False
    nodes = {id: {**node, "role": new} if node.get("role") == old else node for id, node in pinned["body"]["nodes"].items()}
    body = {**pinned["body"], "nodes": nodes}
    journal.append({RENAMED: {old: new}, "source": "engine"})
    journal.append({"scheme": {**pinned, "body": body, "digest": digest(from_body(pinned.get("name", ""), body))}, "source": "engine"})
    return True


MIGRATIONS: dict[str, Callable[[Journal], bool]] = {
    "role architect is splitter": lambda journal: rename_role(journal, "architect", "splitter"),
}


def run(engine) -> list[str]:
    """Apply the migrations not yet marked done to the journals of the engine's repository, each under the task's step lock; the
    references changed. `inbox.AnswerError` when a task stays busy: that migration is not marked and is run again."""
    notices = Journal(engine.repository, NOTICES, engine.state)
    done = {entry[DONE] for entry in notices.read() if DONE in entry}
    names = [name for repository, name in Journal.all(engine.state) if repository == engine.repository]
    if not names:
        return []       # nothing is open: a repository without journals gets no marker
    changed = []
    for id, migrate in MIGRATIONS.items():
        if id in done:
            continue
        for name in names:
            journal = Journal(engine.repository, name, engine.state)
            with inbox.step_lock(journal, engine.loaded.value("inbox.answer_wait")):
                if migrate(journal):
                    changed.append(f"{engine.repository}#{name}")
        notices.append({DONE: id, "source": "engine"})
    return changed
