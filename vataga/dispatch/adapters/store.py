"""The core's store: SQLite in WAL mode at `<state>/core/core.db` (`docs/adr/0015-work-is-pulled-under-a-lease.md`, Contract).

It holds no truth the journals do not (decision 4). Every grant or renewal is one `BEGIN IMMEDIATE` transaction, so two
executors, in threads or in processes, never hold one task. A thread has its own connection.
"""
import os
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Callable

from vataga.dispatch.domain.lease import Executor, Generation, Lease, Ready

NO_GENERATION: Generation = (0, "", 0)

SCHEMA = """
CREATE TABLE IF NOT EXISTS ready   (reference TEXT PRIMARY KEY, repository TEXT NOT NULL, reason TEXT NOT NULL,
                                    since REAL NOT NULL, due REAL NOT NULL);
CREATE TABLE IF NOT EXISTS leases  (reference TEXT PRIMARY KEY, repository TEXT NOT NULL, machine TEXT NOT NULL,
                                    epoch INTEGER NOT NULL, term_number INTEGER NOT NULL, term_name TEXT NOT NULL,
                                    seq INTEGER NOT NULL, since REAL NOT NULL, until REAL NOT NULL);
CREATE TABLE IF NOT EXISTS epochs  (machine TEXT PRIMARY KEY, epoch INTEGER NOT NULL);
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

    def drop_ready(self, reference: str) -> bool:
        """Whether the task was still ready: another executor may have taken it between the look and this transaction."""
        return self.db.execute("DELETE FROM ready WHERE reference = ?", (reference,)).rowcount > 0


class Store:
    """`ttl` is the settings' `lease.ttl`; `generation` gives the generation a grant of a reference carries (the hub's
    `(term, seq)`; off a hub the constant)."""

    def __init__(self, path, ttl: int, generation: Callable[[str], Generation] = lambda reference: NO_GENERATION):
        self.path, self.ttl, self.generation = Path(path), ttl, generation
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
        """One row per task: a second event keeps the first `since` and the earliest `due`."""
        with self.transaction() as tx:
            tx.db.execute("INSERT INTO ready VALUES (?, ?, ?, ?, ?) ON CONFLICT(reference) DO UPDATE SET reason = excluded.reason, "
                       "due = MIN(due, excluded.due)", (item.reference, item.repository, item.reason, item.since, item.due))

    def ready(self, now: float | None = None) -> list[Ready]:
        """The ready tasks, the earliest due first; with `now`, only those due."""
        where, args = ("WHERE due <= ?", (now,)) if now is not None else ("", ())
        rows = self.connection().execute(f"SELECT reference, repository, reason, since, due FROM ready {where} ORDER BY due, since, reference", args)
        return [Ready(*row) for row in rows]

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
