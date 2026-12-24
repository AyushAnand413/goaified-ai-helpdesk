"""One shared, fail-closed ledger. No prompts, responses or key identifiers."""

import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from app.settings import Settings


class QuotaError(RuntimeError):
    pass


class Ledger:
    def __init__(self, settings: Settings, path=Path(".quota/usage.sqlite3")):
        self.settings = settings
        self.path = path

    def reserve_request(self, purpose: str, now: datetime):
        self._record(purpose, now)

    def block(self, now: datetime):
        self._record("blocked", now)

    def delay(self, now: datetime) -> float | None:
        """Seconds until a development request is possible, or None if paused."""
        try:
            return self._record(None, now)
        except QuotaError:
            return None

    def _record(self, purpose, now):
        cfg = self.settings
        day = now.astimezone(ZoneInfo("America/Los_Angeles")).date().isoformat()
        if purpose != "blocked" and (
            cfg.gemini_verified_date != day or not cfg.gemini_external_used.isdecimal()
        ):
            raise QuotaError("Check project usage")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS usage (at REAL, day TEXT, purpose TEXT)"
            )
            if purpose != "blocked":
                first, daily, blocked = conn.execute(
                    """SELECT (SELECT at FROM usage WHERE at > ?
                                      ORDER BY at DESC LIMIT 1 OFFSET ?),
                              count(*) FILTER (WHERE day=?),
                              count(*) FILTER (WHERE purpose='blocked' AND (day=? OR at>?))
                       FROM usage""",
                    (
                        now.timestamp() - 60,
                        cfg.gemini_rpm - 1,
                        day,
                        day,
                        now.timestamp() - 86400,
                    ),
                ).fetchone()
                cap = cfg.gemini_rpd - int(cfg.gemini_external_used)
                if purpose != "demo":
                    cap -= cfg.gemini_demo_reserve
                if blocked or daily >= cap:
                    raise QuotaError("Project budget unavailable")
                if purpose is None:
                    return 0 if first is None else first + 60 - now.timestamp()
                if first is not None:
                    raise QuotaError("Minute limit reached")
            conn.execute(
                "INSERT INTO usage VALUES (?,?,?)", (now.timestamp(), day, purpose)
            )
