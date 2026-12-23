"""The cache in the core's store (`docs/adr/0016-a-source-reads-within-its-budget.md`, Contract): SQLite in WAL mode, the file of
`vataga/dispatch/adapters/store.py` (`<state>/core/core.db`). Losing it costs one read of each entry."""
import sqlite3
import threading
from dataclasses import dataclass
from pathlib import Path

from vataga.intake.adapters import codec
from vataga.intake.domain.cache import Key

SCHEMA = """
CREATE TABLE IF NOT EXISTS facts   (key TEXT PRIMARY KEY, source TEXT NOT NULL, value TEXT, etag TEXT, read_at REAL NOT NULL,
                                    stale INTEGER NOT NULL DEFAULT 0, listed_at REAL);
CREATE TABLE IF NOT EXISTS readers (key TEXT NOT NULL, reference TEXT NOT NULL, PRIMARY KEY (key, reference));
CREATE TABLE IF NOT EXISTS wanted  (key TEXT NOT NULL, reference TEXT NOT NULL, since REAL NOT NULL, PRIMARY KEY (key, reference));
"""


@dataclass(frozen=True)
class Entry:
    key: Key
    source: str
    value: object
    etag: str | None
    read_at: float
    stale: bool
    listed_at: float | None


class FactStore:
    def __init__(self, path):
        self.path = Path(path)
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

    def close(self) -> None:
        with self._guard:
            for db in self._open:
                db.close()
            self._open.clear()
        self._local = threading.local()

    # ---- the entries

    def entry(self, key: Key) -> Entry | None:
        row = self.connection().execute("SELECT source, value, etag, read_at, stale, listed_at FROM facts WHERE key = ?", (key.text(),)).fetchone()
        if row is None:
            return None
        source, value, etag, read_at, marked, listed_at = row
        return Entry(key, source, None if value is None else codec.loads(value), etag, read_at, bool(marked), listed_at)

    def put(self, key: Key, source: str, value, etag: str | None, now: float, listed: bool = False) -> None:
        """The entry as read now: fresh, whatever it was. `listed`: a list read answered it."""
        self.connection().execute(
            "INSERT INTO facts (key, source, value, etag, read_at, stale, listed_at) VALUES (?, ?, ?, ?, ?, 0, ?) "
            "ON CONFLICT(key) DO UPDATE SET source = excluded.source, value = excluded.value, etag = excluded.etag, read_at = excluded.read_at, "
            "stale = 0, listed_at = excluded.listed_at", (key.text(), source, codec.dumps(value), etag, now, now if listed else None))

    def keys(self, source: str | None = None) -> list[Key]:
        where, args = ("WHERE source = ?", (source,)) if source is not None else ("", ())
        return [Key.of(row[0]) for row in self.connection().execute(f"SELECT key FROM facts {where} ORDER BY key", args)]

    def mark_stale(self, keys) -> None:
        self.connection().executemany("UPDATE facts SET stale = 1 WHERE key = ?", [(key.text(),) for key in keys])

    # ---- who reads and who waits

    def add_reader(self, key: Key, reference: str) -> None:
        self.connection().execute("INSERT OR IGNORE INTO readers VALUES (?, ?)", (key.text(), reference))

    def readers(self, key: Key) -> list[str]:
        return [row[0] for row in self.connection().execute("SELECT reference FROM readers WHERE key = ? ORDER BY reference", (key.text(),))]

    def read_by(self, reference: str) -> list[Key]:
        return [Key.of(row[0]) for row in self.connection().execute("SELECT key FROM readers WHERE reference = ? ORDER BY key", (reference,))]

    def add_wanted(self, key: Key, reference: str, now: float) -> None:
        self.connection().execute("INSERT OR IGNORE INTO wanted VALUES (?, ?, ?)", (key.text(), reference, now))

    def wanted(self) -> list[tuple[Key, str]]:
        """`(key, reference)` of what a task waits for, the oldest first."""
        rows = self.connection().execute("SELECT key, reference FROM wanted ORDER BY since, key, reference")
        return [(Key.of(text), reference) for text, reference in rows]

    def drop_wanted(self, key: Key) -> list[str]:
        db = self.connection()
        references = [row[0] for row in db.execute("SELECT reference FROM wanted WHERE key = ? ORDER BY reference", (key.text(),))]
        db.execute("DELETE FROM wanted WHERE key = ?", (key.text(),))
        return references
