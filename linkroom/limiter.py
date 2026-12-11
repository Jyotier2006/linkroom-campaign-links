"""Sliding-window policy. Call within the same write transaction as link insertion."""

import sqlite3

from .errors import CreationLimited

SECOND = 1_000_000
WINDOW = 60 * SECOND
CAPACITY = 5


def check_allowance(db: sqlite3.Connection, client_ip: str, now: int) -> None:
    # Keep an event exactly 60 seconds old outside the active window.
    events = db.execute(
        """SELECT created_us FROM creation_events
           WHERE client_ip = ? AND created_us > ?
           ORDER BY created_us DESC LIMIT ?""",
        (client_ip, now - WINDOW, CAPACITY),
    ).fetchall()
    if len(events) == CAPACITY:
        remaining = events[-1]["created_us"] + WINDOW - now
        raise CreationLimited((remaining + SECOND - 1) // SECOND)


def record_creation(db: sqlite3.Connection, client_ip: str, now: int) -> None:
    db.execute("DELETE FROM creation_events WHERE created_us <= ?", (now - WINDOW,))
    db.execute("INSERT INTO creation_events VALUES (?, ?)", (client_ip, now))
