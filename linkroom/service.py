"""Transactional use cases for creating, opening, and inspecting campaign links."""

import secrets
import string
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from . import limiter
from .database import transaction
from .errors import CodeGenerationBusy, CodeTaken, LinkMissing

MICROS_PER_DAY = 86_400 * limiter.SECOND
RECENT_LIMIT = 10
CODE_ALPHABET = string.ascii_lowercase + string.digits


def now_us() -> int:
    return time.time_ns() // 1_000


def random_code() -> str:
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))


def as_utc(micros: int) -> str:
    seconds, remainder = divmod(micros, limiter.SECOND)
    timestamp = datetime.fromtimestamp(seconds, UTC).replace(microsecond=remainder)
    return timestamp.isoformat(timespec="microseconds").replace("+00:00", "Z")


class LinkService:
    def __init__(
        self,
        database: Path,
        clock: Callable[[], int] = now_us,
        code_factory: Callable[[], str] = random_code,
    ):
        self.database = database
        self.clock = clock
        self.code_factory = code_factory

    def create(self, destination: str, custom_code: str | None, client_ip: str) -> dict:
        client = limiter.client_key(client_ip)
        with transaction(self.database, write=True) as db:
            now = self.clock()  # Read the time after acquiring the writer lock.
            limiter.check_allowance(db, client, now)
            limiter.record(db, limiter.ATTEMPTS, client, now)
            code = self._insert(db, destination, custom_code, now)
            if code is not None:
                limiter.record(db, limiter.CREATIONS, client, now)
        # Raise only after the commit, so a rejected duplicate still counts as an attempt.
        if code is None:
            raise CodeTaken
        return {"code": code, "original_url": destination, "created_at": as_utc(now)}

    def _insert(self, db, destination: str, custom_code: str | None, now: int) -> str | None:
        """Store the link and return its code, or None when the custom code is taken."""
        for _ in range(12):
            code = custom_code or self.code_factory()
            result = db.execute(
                """INSERT INTO links (code, destination, created_us) VALUES (?, ?, ?)
                   ON CONFLICT(code) DO NOTHING""",
                (code, destination, now),
            )
            if result.rowcount:
                return code
            if custom_code is not None:
                return None
        raise CodeGenerationBusy  # Rolls back: a server-side failure costs the client nothing.

    def open(self, code: str) -> str:
        """Record one visit and return the destination."""
        with transaction(self.database, write=True) as db:
            destination = self._destination(db, code)
            db.execute(
                "INSERT INTO visits (link_code, visited_us) VALUES (?, ?)", (code, self.clock())
            )
            return destination

    def peek(self, code: str) -> str:
        """Return the destination without recording a visit."""
        with transaction(self.database) as db:
            return self._destination(db, code)

    @staticmethod
    def _destination(db, code: str) -> str:
        link = db.execute("SELECT destination FROM links WHERE code = ?", (code,)).fetchone()
        if link is None:
            raise LinkMissing
        return link["destination"]

    def stats(self, code: str) -> dict:
        # All three aggregates and the link are read from the same snapshot.
        with transaction(self.database) as db:
            link = db.execute("SELECT * FROM links WHERE code = ?", (code,)).fetchone()
            if link is None:
                raise LinkMissing
            total = db.execute(
                "SELECT COUNT(*) FROM visits WHERE link_code = ?", (code,)
            ).fetchone()[0]
            recent = db.execute(
                """SELECT visited_us FROM visits WHERE link_code = ?
                   ORDER BY visited_us DESC, id DESC LIMIT ?""",
                (code, RECENT_LIMIT),
            ).fetchall()
            today = self.clock() // MICROS_PER_DAY
            first = today - 6
            totals = dict(
                db.execute(
                    """SELECT visited_us / ? AS day_number, COUNT(*) FROM visits
                   WHERE link_code = ? AND visited_us >= ? AND visited_us < ?
                   GROUP BY day_number""",
                    (MICROS_PER_DAY, code, first * MICROS_PER_DAY, (today + 1) * MICROS_PER_DAY),
                )
            )
        times = [as_utc(row["visited_us"]) for row in recent]
        daily = [
            {"date": as_utc(day * MICROS_PER_DAY)[:10], "clicks": totals.get(day, 0)}
            for day in range(first, today + 1)
        ]
        return {
            "code": code,
            "original_url": link["destination"],
            "created_at": as_utc(link["created_us"]),
            "total_clicks": total,
            "last_accessed_at": times[0] if times else None,
            "recent_accesses": times,
            "daily_clicks": daily,
        }
