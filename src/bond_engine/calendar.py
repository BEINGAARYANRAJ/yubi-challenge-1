"""Holiday calendars and business-day date adjustment rules."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import FrozenSet, Iterable

from bond_engine.types import BusinessDayConvention


@dataclass(frozen=True, slots=True)
class HolidayCalendar:
    """Deterministic business-day calendar with configurable weekends and holidays."""

    name: str = "TARGET_DEFAULT"
    holidays: FrozenSet[date] = field(default_factory=frozenset)
    weekend_weekdays: FrozenSet[int] = field(default_factory=lambda: frozenset({5, 6}))  # Sat, Sun

    @classmethod
    def from_dates(cls, name: str, holiday_dates: Iterable[date]) -> "HolidayCalendar":
        return cls(name=name, holidays=frozenset(holiday_dates))

    def is_business_day(self, d: date) -> bool:
        return d.weekday() not in self.weekend_weekdays and d not in self.holidays

    def adjust(self, d: date, convention: BusinessDayConvention) -> date:
        if convention == BusinessDayConvention.UNADJUSTED:
            return d

        if convention == BusinessDayConvention.FOLLOWING:
            cur = d
            while not self.is_business_day(cur):
                cur += timedelta(days=1)
            return cur

        if convention == BusinessDayConvention.PRECEDING:
            cur = d
            while not self.is_business_day(cur):
                cur -= timedelta(days=1)
            return cur

        if convention == BusinessDayConvention.MODIFIED_FOLLOWING:
            adj = self.adjust(d, BusinessDayConvention.FOLLOWING)
            if adj.month != d.month:
                return self.adjust(d, BusinessDayConvention.PRECEDING)
            return adj

        if convention == BusinessDayConvention.MODIFIED_PRECEDING:
            adj = self.adjust(d, BusinessDayConvention.PRECEDING)
            if adj.month != d.month:
                return self.adjust(d, BusinessDayConvention.FOLLOWING)
            return adj

        raise ValueError(f"Unsupported business day convention: {convention}")

    def add_business_days(self, d: date, n: int) -> date:
        """Advance or rewind `n` business days deterministically."""
        if n == 0:
            return d
        step = 1 if n > 0 else -1
        remaining = abs(n)
        cur = d
        while remaining > 0:
            cur += timedelta(days=step)
            if self.is_business_day(cur):
                remaining -= 1
        return cur
