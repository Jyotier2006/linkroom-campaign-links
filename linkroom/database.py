"""SQLite lifetime, schema, and explicit transaction boundaries."""

import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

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
    with closing(sqlite3.connect(path, timeout=5, isolation_level=None)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        yield db


def initialize(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with connect(path) as db:
        db.execute("PRAGMA journal_mode = WAL")
        db.executescript(SCHEMA)


@contextmanager
def transaction(path: Path, *, write: bool = False) -> Iterator[sqlite3.Connection]:
    with connect(path) as db:
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        try:
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
