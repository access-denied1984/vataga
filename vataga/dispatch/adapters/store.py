"""The core's store: SQLite in WAL mode at `<state>/core/core.db` (Contract).

It holds no truth the journals do not (decision 4). Every grant or renewal is one `BEGIN IMMEDIATE` transaction, so two
executors, in threads or in processes, never hold one task. A thread has its own connection.
"""
import json
import os
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Callable

from vataga.dispatch.domain.lease import Executor, Generation, Lease, Ready

NO_GENERATION: Generation = (0, "", 0)
HELD_SLOTS = "held_slots"       # the `meta` key: the slots the core holds, for the process that reports the machine's free ones

SCHEMA = """
CREATE TABLE IF NOT EXISTS ready   (reference TEXT PRIMARY KEY, repository TEXT NOT NULL, reason TEXT NOT NULL,
                                    since REAL NOT NULL, due REAL NOT NULL);
CREATE TABLE IF NOT EXISTS held    (reference TEXT PRIMARY KEY, repository TEXT NOT NULL, due REAL NOT NULL);
CREATE TABLE IF NOT EXISTS leases  (reference TEXT PRIMARY KEY, repository TEXT NOT NULL, machine TEXT NOT NULL,
                                    epoch INTEGER NOT NULL, term_number INTEGER NOT NULL, term_name TEXT NOT NULL,
                                    seq INTEGER NOT NULL, since REAL NOT NULL, until REAL NOT NULL);
CREATE TABLE IF NOT EXISTS epochs  (machine TEXT PRIMARY KEY, epoch INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS hung    (reference TEXT PRIMARY KEY, node TEXT NOT NULL, since REAL NOT NULL);
CREATE TABLE IF NOT EXISTS refs    (reference TEXT PRIMARY KEY, repository TEXT NOT NULL, workflow TEXT NOT NULL,
                                    ended INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS events  (id INTEGER PRIMARY KEY, at REAL NOT NULL, kind TEXT NOT NULL, reference TEXT,
                                    repository TEXT, body TEXT);
CREATE TABLE IF NOT EXISTS meta    (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""
LEASE = "reference, machine, epoch, term_number, term_name, seq, since, until"


def lease_of(row) -> Lease:
    reference, machine, epoch, number, name, seq, since, until = row
    return Lease(reference, Executor(machine, epoch), (number, name, seq), since, until)


def repository_of(reference: str) -> str:
    return reference.rpartition("#")[0]


class Tx:
    """What a use case does inside one `BEGIN IMMEDIATE` transaction."""

    def __init__(self, db: sqlite3.Connection):
        self.db = db

    def lease(self, reference: str) -> Lease | None:
        row = self.db.execute(f"SELECT {LEASE} FROM leases WHERE reference = ?", (reference,)).fetchone()
        return None if row is None else lease_of(row)

    def put_lease(self, lease: Lease) -> None:
        self.db.execute("INSERT OR REPLACE INTO leases VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (lease.reference, repository_of(lease.reference), lease.executor.machine, lease.executor.epoch,
                         *lease.generation, lease.since, lease.until))

    def put_ready(self, item: Ready) -> None:
        """One row per task: a second event keeps the first `since` and the earliest `due`."""
        self.db.execute("INSERT INTO ready VALUES (?, ?, ?, ?, ?) ON CONFLICT(reference) DO UPDATE SET reason = excluded.reason, "
                        "due = MIN(due, excluded.due)", (item.reference, item.repository, item.reason, item.since, item.due))

    def put_held(self, reference: str, repository: str, due: float) -> None:
        """The task is due at `due` only until the next pass of the repository begins (`release_held`)."""
        self.db.execute("INSERT OR REPLACE INTO held VALUES (?, ?, ?)", (reference, repository, due))

    def release_held(self, repository: str, now: float) -> None:
        """A pass begins: the tasks held for it are due. One taken or given another time meanwhile stays as it is."""
        self.db.execute("UPDATE ready SET due = ? WHERE (reference, due) IN (SELECT reference, due FROM held WHERE repository = ?)",
                        (now, repository))
        self.db.execute("DELETE FROM held WHERE repository = ?", (repository,))

    def drop_lease(self, reference: str) -> None:
        self.db.execute("DELETE FROM leases WHERE reference = ?", (reference,))

    def ref(self, reference: str) -> tuple[str, bool] | None:
        """`(workflow, ended)` of a reference known, else None."""
        row = self.db.execute("SELECT workflow, ended FROM refs WHERE reference = ?", (reference,)).fetchone()
        return None if row is None else (row[0], bool(row[1]))

    def put_ref(self, reference: str, repository: str, workflow: str, ended: bool) -> None:
        self.db.execute("INSERT INTO refs VALUES (?, ?, ?, ?) ON CONFLICT(reference) DO UPDATE SET workflow = excluded.workflow, "
                        "ended = excluded.ended", (reference, repository, workflow, int(ended)))

    def set_ended(self, reference: str, ended: bool) -> None:
        self.db.execute("UPDATE refs SET ended = ? WHERE reference = ?", (int(ended), reference))

    def live_refs(self, repository: str) -> list[str]:
        """The references of the repository whose round has not ended."""
        rows = self.db.execute("SELECT reference FROM refs WHERE repository = ? AND ended = 0 ORDER BY reference", (repository,))
        return [row[0] for row in rows]

    def put_hung(self, reference: str, node: str, since: float) -> None:
        self.db.execute("INSERT OR REPLACE INTO hung VALUES (?, ?, ?)", (reference, node, since))

    def drop_hung(self, reference: str) -> None:
        self.db.execute("DELETE FROM hung WHERE reference = ?", (reference,))

    def add_event(self, at: float, kind: str, repository: str | None, reference: str | None, body: dict, keep: int) -> None:
        """The event, and no more than `keep` of them: the oldest go first."""
        self.db.execute("INSERT INTO events (at, kind, reference, repository, body) VALUES (?, ?, ?, ?, ?)",
                        (at, kind, reference, repository, json.dumps(body, sort_keys=True)))
        self.db.execute("DELETE FROM events WHERE id <= (SELECT MAX(id) FROM events) - ?", (keep,))

    def set_left(self, reference: str, left: bool) -> None:
        """Whether the task left the queue before it was begun: kept in `meta`, so that a restarted core knows it."""
        if left:
            self.db.execute("INSERT OR REPLACE INTO meta VALUES (?, '1')", (f"left:{reference}",))
        else:
            self.db.execute("DELETE FROM meta WHERE key = ?", (f"left:{reference}",))

    def left(self, reference: str) -> bool:
        return self.db.execute("SELECT 1 FROM meta WHERE key = ?", (f"left:{reference}",)).fetchone() is not None

    def drop_ready(self, reference: str) -> bool:
        """Whether the task was still ready: another executor may have taken it between the look and this transaction."""
        return self.db.execute("DELETE FROM ready WHERE reference = ?", (reference,)).rowcount > 0


class Store:
    """`ttl` is the settings' `lease.ttl`; `generation` gives the generation a grant of a reference carries (the hub's
    `(term, seq)`; off a hub the constant)."""

    def __init__(self, path, ttl: int, generation: Callable[[str], Generation] = lambda reference: NO_GENERATION, keep: int = 10000):
        self.path, self.ttl, self.generation, self.keep = Path(path), ttl, generation, keep
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._local, self._open, self._guard = threading.local(), [], threading.Lock()
        self.connection().executescript(SCHEMA)

    def connection(self) -> sqlite3.Connection:
        db = getattr(self._local, "db", None)
        if db is None:
            db = sqlite3.connect(self.path, timeout=30, isolation_level=None, check_same_thread=False)
            db.execute("PRAGMA journal_mode=WAL")
            self._local.db = db
            with self._guard:
                self._open.append(db)
        return db

    @contextmanager
    def transaction(self):
        db = self.connection()
        db.execute("BEGIN IMMEDIATE")
        try:
            yield Tx(db)
            db.execute("COMMIT")
        except BaseException:
            db.execute("ROLLBACK")
            raise

    def close(self) -> None:
        with self._guard:
            for db in self._open:
                db.close()
            self._open.clear()
        self._local = threading.local()

    # ---- the ready tasks

    def add_ready(self, item: Ready) -> None:
        with self.transaction() as tx:
            tx.put_ready(item)

    def ready(self, now: float | None = None) -> list[Ready]:
        """The ready tasks, the earliest due first; with `now`, only those due."""
        where, args = ("WHERE due <= ?", (now,)) if now is not None else ("", ())
        rows = self.connection().execute(f"SELECT reference, repository, reason, since, due FROM ready {where} ORDER BY due, since, reference", args)
        return [Ready(*row) for row in rows]

    # ---- the events, the references, the hung steps

    def events(self, reference: str | None = None, kind: str | None = None) -> list[tuple[int, float, str, str | None, str | None, dict]]:
        """`(id, at, kind, reference, repository, body)` of the events kept, oldest first; of a `reference` and a `kind` when given."""
        where = " AND ".join(f"{column} = ?" for column, value in (("reference", reference), ("kind", kind)) if value is not None)
        args = tuple(value for value in (reference, kind) if value is not None)
        rows = self.connection().execute(f"SELECT id, at, kind, reference, repository, body FROM events {'WHERE ' + where if where else ''} ORDER BY id", args)
        return [(id, at, kind, reference, repository, json.loads(body)) for id, at, kind, reference, repository, body in rows]

    def events_after(self, last: int) -> list[tuple[int, float, str, str | None, str | None, dict]]:
        """The events kept whose id is above `last`, oldest first (what another process wrote since the executor looked)."""
        rows = self.connection().execute("SELECT id, at, kind, reference, repository, body FROM events WHERE id > ? ORDER BY id", (last,))
        return [(id, at, kind, reference, repository, json.loads(body)) for id, at, kind, reference, repository, body in rows]

    def last_event(self) -> int:
        return self.connection().execute("SELECT COALESCE(MAX(id), 0) FROM events").fetchone()[0]

    def refs(self, repository: str | None = None) -> list[tuple[str, str, str, bool]]:
        """`(reference, repository, workflow, ended)` of every reference known, of a `repository` when given."""
        where, args = ("WHERE repository = ?", (repository,)) if repository is not None else ("", ())
        rows = self.connection().execute(f"SELECT reference, repository, workflow, ended FROM refs {where} ORDER BY reference", args)
        return [(reference, repository, workflow, bool(ended)) for reference, repository, workflow, ended in rows]

    def hung(self) -> dict[str, tuple[str, float]]:
        """`{reference: (node, since)}` of the steps whose threads are hung."""
        return {reference: (node, since) for reference, node, since in self.connection().execute("SELECT reference, node, since FROM hung")}

    # ---- the leases

    def lease(self, reference: str) -> Lease | None:
        return Tx(self.connection()).lease(reference)

    def leases(self) -> list[Lease]:
        return [lease_of(row) for row in self.connection().execute(f"SELECT {LEASE} FROM leases ORDER BY reference")]

    # ---- the epochs

    def take_epoch(self, machine: str, file) -> int:
        """The machine's next epoch: above the store's and the lock file's `file`, which is written before it is returned."""
        file = Path(file)
        file.parent.mkdir(parents=True, exist_ok=True)
        with self.transaction() as tx:
            db = tx.db
            row = db.execute("SELECT epoch FROM epochs WHERE machine = ?", (machine,)).fetchone()
            try:
                written = int(file.read_text().strip())
            except (OSError, ValueError):
                written = 0
            epoch = max(row[0] if row else 0, written) + 1
            db.execute("INSERT INTO epochs VALUES (?, ?) ON CONFLICT(machine) DO UPDATE SET epoch = excluded.epoch", (machine, epoch))
            scratch = file.with_name(file.name + ".tmp")
            scratch.write_text(f"{epoch}\n")
            os.replace(scratch, file)
        return epoch

    # ---- meta

    def meta(self, key: str) -> str | None:
        row = self.connection().execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return None if row is None else row[0]

    def set_meta(self, key: str, value: str) -> None:
        with self.transaction() as tx:
            tx.db.execute("INSERT INTO meta VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))
