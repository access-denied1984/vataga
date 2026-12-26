"""The cache in the core's store (Contract): SQLite in WAL mode, the file of
`vataga/dispatch/adapters/store.py` (`<state>/core/core.db`). Losing it costs one read of each entry."""
import json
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
CREATE TABLE IF NOT EXISTS spent   (account TEXT NOT NULL, at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS spent_account ON spent (account, at);
CREATE TABLE IF NOT EXISTS busy    (account TEXT PRIMARY KEY, until REAL NOT NULL, since REAL NOT NULL, why TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS reserve (account TEXT PRIMARY KEY, remaining INTEGER NOT NULL, reset REAL NOT NULL, at REAL NOT NULL);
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


@dataclass(frozen=True)
class Busy:
    """An account that takes no request until `until`; `since` is when it became busy, `why` is `refused`: the source said so."""
    account: str
    until: float
    since: float
    why: str


@dataclass(frozen=True)
class Reserve:
    """The last `x-ratelimit-remaining` and `x-ratelimit-reset` an account was told, and when."""
    account: str
    remaining: int
    reset: float
    at: float


class FactStore:
    def __init__(self, path):
        self.path = Path(path)
        self.budget_lock = threading.Lock()     # a request is checked against the window and counted in one step
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._local, self._open, self._guard = threading.local(), [], threading.Lock()
        self.connection().executescript(SCHEMA)
        self._drop_keys_of_no_repository()

    def connection(self) -> sqlite3.Connection:
        db = getattr(self._local, "db", None)
        if db is None:
            db = sqlite3.connect(self.path, timeout=30, isolation_level=None, check_same_thread=False)
            db.execute("PRAGMA journal_mode=WAL")
            self._local.db = db
            with self._guard:
                self._open.append(db)
        return db

    def _drop_keys_of_no_repository(self) -> None:
        """A store written before a key named its repository: its entries could be any repository's, so they are dropped and read anew. Who read
        and who waits is kept, under the repository of the task, so that a waiting task is still made ready."""
        db = self.connection()
        old = "json_array_length(key) = 3"
        if not any(db.execute(f"SELECT 1 FROM {table} WHERE {old} LIMIT 1").fetchone() for table in ("facts", "readers", "wanted")):
            return
        db.execute("BEGIN IMMEDIATE")
        with db:
            db.execute(f"DELETE FROM facts WHERE {old}")
            for table, columns in (("readers", ""), ("wanted", ", since")):
                for text, reference, *rest in db.execute(f"SELECT key, reference{columns} FROM {table} WHERE {old}").fetchall():
                    repository = reference.rpartition("#")[0]
                    if repository:
                        port, method, args = json.loads(text)
                        key = Key(port, method, tuple(args), repository)
                        db.execute(f"INSERT OR IGNORE INTO {table} VALUES (?, ?{', ?' * len(rest)})", (key.text(), reference, *rest))
                db.execute(f"DELETE FROM {table} WHERE {old}")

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

    def keys(self, source: str | None = None, repository: str | None = None) -> list[Key]:
        where, args = ("WHERE source = ?", (source,)) if source is not None else ("", ())
        found = [Key.of(row[0]) for row in self.connection().execute(f"SELECT key FROM facts {where} ORDER BY key", args)]
        return found if repository is None else [key for key in found if key.repository == repository]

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

    def is_wanted(self, key: Key) -> bool:
        return self.connection().execute("SELECT 1 FROM wanted WHERE key = ? LIMIT 1", (key.text(),)).fetchone() is not None

    def drop_wanted(self, key: Key, reference: str | None = None) -> list[str]:
        """The rows of `key` dropped, only that of `reference` when one is given; the references they named."""
        db = self.connection()
        where, args = ("key = ?", (key.text(),)) if reference is None else ("key = ? AND reference = ?", (key.text(), reference))
        references = [row[0] for row in db.execute(f"SELECT reference FROM wanted WHERE {where} ORDER BY reference", args)]
        db.execute(f"DELETE FROM wanted WHERE {where}", args)
        return references

    # ---- the budgets

    def spent(self, account: str, since: float) -> list[float]:
        """When each request of `account` after `since` was spent, oldest first."""
        rows = self.connection().execute("SELECT at FROM spent WHERE account = ? AND at > ? ORDER BY at", (account, since))
        return [row[0] for row in rows]

    def add_spent(self, account: str, at: float, forget_before: float) -> None:
        """One request of `account` spent at `at`; those spent before `forget_before` have left every window and are dropped."""
        db = self.connection()
        db.execute("INSERT INTO spent VALUES (?, ?)", (account, at))
        db.execute("DELETE FROM spent WHERE account = ? AND at <= ?", (account, forget_before))

    def busy(self, account: str) -> Busy | None:
        row = self.connection().execute("SELECT until, since, why FROM busy WHERE account = ?", (account,)).fetchone()
        return None if row is None else Busy(account, *row)

    def set_busy(self, account: str, until: float, since: float, why: str) -> None:
        self.connection().execute(
            "INSERT INTO busy VALUES (?, ?, ?, ?) ON CONFLICT(account) DO UPDATE SET until = excluded.until, since = excluded.since, why = excluded.why",
            (account, until, since, why))

    def clear_busy(self, account: str) -> bool:
        """Whether the account was busy."""
        return self.connection().execute("DELETE FROM busy WHERE account = ?", (account,)).rowcount > 0

    def reserve(self, account: str) -> Reserve | None:
        row = self.connection().execute("SELECT remaining, reset, at FROM reserve WHERE account = ?", (account,)).fetchone()
        return None if row is None else Reserve(account, *row)

    def set_reserve(self, account: str, remaining: int, reset: float, now: float) -> None:
        self.connection().execute(
            "INSERT INTO reserve VALUES (?, ?, ?, ?) ON CONFLICT(account) DO UPDATE SET remaining = excluded.remaining, reset = excluded.reset, at = excluded.at",
            (account, remaining, reset, now))
