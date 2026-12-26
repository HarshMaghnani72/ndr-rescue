"""Injectable IST clock so date rules are testable."""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")


class Clock:
    def now(self) -> datetime:
        return datetime.now(IST)


class FixedClock(Clock):
    def __init__(self, dt: datetime):
        self.dt = dt if dt.tzinfo else dt.replace(tzinfo=IST)

    def now(self) -> datetime:
        return self.dt
