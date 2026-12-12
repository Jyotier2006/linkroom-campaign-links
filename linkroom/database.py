"""SQLite lifetime, schema, connection reuse and explicit transaction boundaries."""

import queue
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

BUSY_TIMEOUT = 5  # Seconds a request waits for the database before the API answers 503.

SCHEMA = """
CREATE TABLE IF NOT EXISTS links (
    code TEXT PRIMARY KEY NOT NULL,
    destination TEXT NOT NULL,
    created_us INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS visits (
    id INTEGER PRIMARY KEY,
    link_code TEXT NOT NULL REFERENCES links(code),
    visited_us INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS visits_by_link_time
    ON visits(link_code, visited_us DESC, id DESC);
CREATE TABLE IF NOT EXISTS creation_events (
    client_ip TEXT NOT NULL,
    created_us INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS creations_by_ip_time
    ON creation_events(client_ip, created_us DESC);
CREATE INDEX IF NOT EXISTS creations_by_expiry ON creation_events(created_us);
CREATE TABLE IF NOT EXISTS creation_attempts (
    client_ip TEXT NOT NULL,
    created_us INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS attempts_by_ip_time
    ON creation_attempts(client_ip, created_us DESC);
CREATE INDEX IF NOT EXISTS attempts_by_expiry ON creation_attempts(created_us);
"""


@contextmanager
def connect(path: Path) -> Iterator[sqlite3.Connection]:
    """A one-off connection for setup, health checks and tests."""
    with closing(sqlite3.connect(path, timeout=BUSY_TIMEOUT, isolation_level=None)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        yield db


def initialize(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with connect(path) as db:
        db.execute("PRAGMA journal_mode = WAL")
        db.executescript(SCHEMA)


class Database:
    """Reuses connections and lets this process's writers take turns.

    Opening a SQLite connection takes milliseconds (about 10 ms on Windows), far longer than a
    transaction, so connections are pooled. Writers wait for their turn on a lock rather than in
    SQLite's busy handler, which sleeps in growing steps and could leave a request waiting for
    seconds. Other processes sharing the file still coordinate through SQLite's own locking.
    """

    def __init__(self, path: Path):
        self.path = path
        self.busy_timeout = BUSY_TIMEOUT
        self._idle: queue.SimpleQueue[sqlite3.Connection] = queue.SimpleQueue()
        self._opened: list[sqlite3.Connection] = []
        self._opened_lock = threading.Lock()
        self._writer = threading.Lock()

    @contextmanager
    def transaction(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        with self._turn(write), self._borrow() as db:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            try:
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise

    def close(self) -> None:
        with self._opened_lock:
            for db in self._opened:
                db.close()
            self._opened.clear()
        while True:  # Drop the closed connections still waiting in the pool.
            try:
                self._idle.get_nowait()
            except queue.Empty:
                break

    @contextmanager
    def _turn(self, write: bool) -> Iterator[None]:
        if not write:
            yield
            return
        if not self._writer.acquire(timeout=self.busy_timeout):
            busy = sqlite3.OperationalError("database is locked")
            busy.sqlite_errorcode = sqlite3.SQLITE_BUSY  # Answered with 503, like SQLite's own.
            raise busy
        try:
            yield
        finally:
            self._writer.release()

    @contextmanager
    def _borrow(self) -> Iterator[sqlite3.Connection]:
        try:
            db = self._idle.get_nowait()
        except queue.Empty:
            db = self._open()
        try:
            yield db
        finally:
            if db.in_transaction:  # Only after a failed rollback: never hand that on.
                self._discard(db)
            else:
                self._idle.put(db)

    def _open(self) -> sqlite3.Connection:
        # The pool gives each connection to one thread at a time, so any thread may use it.
        db = sqlite3.connect(
            self.path, timeout=self.busy_timeout, isolation_level=None, check_same_thread=False
        )
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        with self._opened_lock:
            self._opened.append(db)
        return db

    def _discard(self, db: sqlite3.Connection) -> None:
        with self._opened_lock:
            self._opened.remove(db)
        db.close()
