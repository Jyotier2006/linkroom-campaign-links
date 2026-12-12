"""Sliding-window quotas in core Python and SQLite. Call inside the creation write transaction.

Every quota stores one row per event, so "how many in the last 60 seconds" is an exact,
indexed count rather than an estimate. Two quotas apply to each client:

* CREATIONS: at most 5 links created per rolling minute. This is the brief's rule.
* ATTEMPTS: at most 30 requests per rolling minute that reach the database, including
  duplicates rejected with 409. A bot cannot probe for taken names with endless duplicates;
  over the limit, a request is refused before any insert is tried.
"""

import ipaddress
import sqlite3
from dataclasses import dataclass

from .errors import CreationLimited

SECOND = 1_000_000
WINDOW = 60 * SECOND


@dataclass(frozen=True)
class Quota:
    name: str
    table: str
    capacity: int
    reason: str


CREATIONS = Quota("creations", "creation_events", 5, "Creation limit reached.")
ATTEMPTS = Quota("attempts", "creation_attempts", 30, "Too many creation attempts.")
QUOTAS = (CREATIONS, ATTEMPTS)


def client_key(address: str) -> str:
    """Identify a client for quotas. IPv6 is grouped by /64, the block one subscriber gets."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return address  # Not an IP, e.g. a test client name.
    if ip.version == 4:
        return str(ip)
    if ip.ipv4_mapped:
        return str(ip.ipv4_mapped)
    return f"{ipaddress.IPv6Address(int(ip) >> 64 << 64)}/64"


def seconds_until_free(db: sqlite3.Connection, quota: Quota, client: str, now: int) -> int:
    """Return 0 if the client has room, else whole seconds until its oldest event expires."""
    # An event exactly 60 seconds old is already outside the window.
    events = db.execute(
        f"""SELECT created_us FROM {quota.table}
            WHERE client_ip = ? AND created_us > ?
            ORDER BY created_us DESC LIMIT ?""",
        (client, now - WINDOW, quota.capacity),
    ).fetchall()
    if len(events) < quota.capacity:
        return 0
    remaining = events[-1]["created_us"] + WINDOW - now
    return (remaining + SECOND - 1) // SECOND  # Round up, so retrying on time always works.


def check_allowance(db: sqlite3.Connection, client: str, now: int) -> None:
    waits = [(seconds_until_free(db, quota, client, now), quota) for quota in QUOTAS]
    wait, quota = max(waits, key=lambda pair: pair[0])
    if wait:
        raise CreationLimited(wait, quota.name, quota.reason)


def record(db: sqlite3.Connection, quota: Quota, client: str, now: int) -> None:
    db.execute(f"DELETE FROM {quota.table} WHERE created_us <= ?", (now - WINDOW,))
    db.execute(f"INSERT INTO {quota.table} (client_ip, created_us) VALUES (?, ?)", (client, now))
