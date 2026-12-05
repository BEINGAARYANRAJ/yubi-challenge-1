"""Exact ISDA / ICMA / SIA day-count fraction implementations."""

from __future__ import annotations

import calendar as std_calendar
from datetime import date
from decimal import Decimal

from bond_engine.types import DayCountConvention, FINANCIAL_CONTEXT, ONE, ZERO


def is_leap_year(year: int) -> bool:
    return std_calendar.isleap(year)


def last_day_of_month(year: int, month: int) -> int:
    return std_calendar.monthrange(year, month)[1]


def is_end_of_month(d: date) -> bool:
    return d.day == last_day_of_month(d.year, d.month)


def add_months(d: date, months: int, preserve_eom: bool = False) -> date:
    """Shift date by `months` (positive or negative) deterministically."""
    total_months = (d.year * 12 + (d.month - 1)) + months
    target_year, zero_based_month = divmod(total_months, 12)
    target_month = zero_based_month + 1
    month_end = last_day_of_month(target_year, target_month)
    if preserve_eom and is_end_of_month(d):
        target_day = month_end
    else:
        target_day = min(d.day, month_end)
    return date(target_year, target_month, target_day)


def _act_act_isda(start: date, end: date) -> Decimal:
    if start.year == end.year:
        denom = Decimal("366" if is_leap_year(start.year) else "365")
        return FINANCIAL_CONTEXT.divide(Decimal((end - start).days), denom)

    total = ZERO
    # First partial year [start, Jan 1 of start.year + 1)
    first_year_end = date(start.year + 1, 1, 1)
    denom_first = Decimal("366" if is_leap_year(start.year) else "365")
    total = FINANCIAL_CONTEXT.add(
        total,
        FINANCIAL_CONTEXT.divide(Decimal((first_year_end - start).days), denom_first),
    )

    # Full intervening years add 1.0 each
    full_years = end.year - start.year - 1
    if full_years > 0:
        total = FINANCIAL_CONTEXT.add(total, Decimal(full_years))

    # Final partial year [Jan 1 of end.year, end)
    last_year_start = date(end.year, 1, 1)
    if end > last_year_start:
        denom_last = Decimal("366" if is_leap_year(end.year) else "365")
        total = FINANCIAL_CONTEXT.add(
            total,
            FINANCIAL_CONTEXT.divide(Decimal((end - last_year_start).days), denom_last),
        )
    return total


def _act_act_icma(
    start: date,
    end: date,
    frequency: int,
    ref_start: date | None,
    ref_end: date | None,
    eom_rule: bool,
    is_front_stub: bool,
) -> Decimal:
    if frequency <= 0:
        # Zero-coupon / unscheduled fallback uses ACT/365F or ACT/ACT ISDA
        return _act_act_isda(start, end)

    months_per_period = 12 // frequency
    freq_dec = Decimal(frequency)

    # Regular or short-stub single notional period
    if (
        ref_start is not None
        and ref_end is not None
        and ref_end > ref_start
        and start >= ref_start
        and end <= ref_end
    ):
        approx_max_regular_days = int(380 / frequency) + 5
        if (ref_end - ref_start).days <= approx_max_regular_days:
            numer = Decimal((end - start).days)
            denom = FINANCIAL_CONTEXT.multiply(freq_dec, Decimal((ref_end - ref_start).days))
            return FINANCIAL_CONTEXT.divide(numer, denom)

    # Long stub or partial accrued inside a long stub: split across notional periods
    total = ZERO
    if is_front_stub:
        anchor = ref_end if ref_end is not None else end
        cur_end = anchor
        while cur_end > start:
            cur_start = add_months(cur_end, -months_per_period, preserve_eom=eom_rule)
            overlap_start = max(start, cur_start)
            overlap_end = min(end, cur_end)
            if overlap_end > overlap_start:
                period_days = Decimal((cur_end - cur_start).days)
                overlap_days = Decimal((overlap_end - overlap_start).days)
                denom = FINANCIAL_CONTEXT.multiply(freq_dec, period_days)
                total = FINANCIAL_CONTEXT.add(total, FINANCIAL_CONTEXT.divide(overlap_days, denom))
            cur_end = cur_start
    else:
        anchor = ref_start if ref_start is not None else start
        cur_start = anchor
        while cur_start < end:
            cur_end = add_months(cur_start, months_per_period, preserve_eom=eom_rule)
            overlap_start = max(start, cur_start)
            overlap_end = min(end, cur_end)
            if overlap_end > overlap_start:
                period_days = Decimal((cur_end - cur_start).days)
                overlap_days = Decimal((overlap_end - overlap_start).days)
                denom = FINANCIAL_CONTEXT.multiply(freq_dec, period_days)
                total = FINANCIAL_CONTEXT.add(total, FINANCIAL_CONTEXT.divide(overlap_days, denom))
            cur_start = cur_end

    return total


def _thirty_360_us(start: date, end: date) -> Decimal:
    d1, m1, y1 = start.day, start.month, start.year
    d2, m2, y2 = end.day, end.month, end.year

    feb_last_1 = m1 == 2 and d1 == last_day_of_month(y1, 2)
    feb_last_2 = m2 == 2 and d2 == last_day_of_month(y2, 2)

    if feb_last_1 and feb_last_2:
        d2 = 30
    if feb_last_1:
        d1 = 30
    if d2 == 31 and d1 >= 30:
        d2 = 30
    if d1 == 31:
        d1 = 30

    days = (y2 - y1) * 360 + (m2 - m1) * 30 + (d2 - d1)
    return FINANCIAL_CONTEXT.divide(Decimal(days), Decimal("360"))


def _thirty_e_360(start: date, end: date) -> Decimal:
    d1 = 30 if start.day == 31 else start.day
    d2 = 30 if end.day == 31 else end.day
    days = (end.year - start.year) * 360 + (end.month - start.month) * 30 + (d2 - d1)
    return FINANCIAL_CONTEXT.divide(Decimal(days), Decimal("360"))


def year_fraction(
    start: date,
    end: date,
    convention: DayCountConvention,
    *,
    frequency: int = 2,
    ref_start: date | None = None,
    ref_end: date | None = None,
    eom_rule: bool = False,
    is_front_stub: bool = True,
) -> Decimal:
    """Compute exact deterministic year fraction between `start` and `end`."""
    if end < start:
        raise ValueError(f"end date ({end}) cannot precede start date ({start})")
    if end == start:
        return ZERO

    if convention == DayCountConvention.ACT_360:
        return FINANCIAL_CONTEXT.divide(Decimal((end - start).days), Decimal("360"))

    if convention == DayCountConvention.ACT_365F:
        return FINANCIAL_CONTEXT.divide(Decimal((end - start).days), Decimal("365"))

    if convention == DayCountConvention.ACT_ACT_ISDA:
        return _act_act_isda(start, end)

    if convention == DayCountConvention.ACT_ACT_ICMA:
        return _act_act_icma(
            start,
            end,
            frequency=frequency,
            ref_start=ref_start,
            ref_end=ref_end,
            eom_rule=eom_rule,
            is_front_stub=is_front_stub,
        )

    if convention == DayCountConvention.THIRTY_360_US:
        return _thirty_360_us(start, end)

    if convention == DayCountConvention.THIRTY_E_360:
        return _thirty_e_360(start, end)

    raise ValueError(f"Unsupported day count convention: {convention}")
