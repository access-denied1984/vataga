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


class Unmigrated(Exception):
    """Some journals were not migrated, the others were: `failed` is `{reference: the error}`, `changed` the references changed."""

    def __init__(self, changed, failed):
        super().__init__("; ".join(f"{reference}: {error}" for reference, error in failed.items()))
        self.changed, self.failed = changed, failed


def run(engine, only=None) -> list[str]:
    """Apply the migrations not yet marked done to the journals of the engine's repository (`only`: to these references, the ones that
    failed before), each under the task's step lock; the references changed. A journal that is busy or cannot be read does not stop the
    others: `Unmigrated` names it, and no migration is marked done, so it is run again."""
    notices = Journal(engine.repository, NOTICES, engine.state)
    done = {entry[DONE] for entry in notices.read() if DONE in entry}
    names = [name for repository, name in Journal.all(engine.state) if repository == engine.repository]
    if not names:
        return []       # nothing is open: a repository without journals gets no marker
    pending = {id: migrate for id, migrate in MIGRATIONS.items() if id not in done}
    changed, failed = [], {}
    for name in names if pending else ():
        reference = f"{engine.repository}#{name}"
        if only is not None and reference not in only:
            continue
        journal = Journal(engine.repository, name, engine.state)
        try:
            with inbox.step_lock(journal, engine.loaded.value("inbox.answer_wait")):
                if any([migrate(journal) for migrate in pending.values()]):     # a list: every migration is applied
                    changed.append(reference)
        except Exception as error:      # whatever is wrong with one journal, the others are migrated
            failed[reference] = error
    if failed:
        raise Unmigrated(changed, failed)
    for id in pending:
        notices.append({DONE: id, "source": "engine"})
    return changed
