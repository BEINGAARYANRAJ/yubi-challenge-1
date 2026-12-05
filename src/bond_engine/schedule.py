"""Deterministic coupon and amortization schedule generation."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Callable, List, Tuple

from bond_engine.calendar import HolidayCalendar
from bond_engine.daycount import add_months, is_end_of_month, year_fraction
from bond_engine.types import (
    BondSpec,
    BondType,
    BusinessDayConvention,
    CashFlow,
    FINANCIAL_CONTEXT,
    StubConvention,
    ZERO,
    q_price,
)


def _generate_unadjusted_boundaries(
    issue_date: date,
    maturity_date: date,
    frequency: int,
    stub_convention: StubConvention,
    eom_rule: bool,
) -> List[Tuple[date, date, date, date, bool]]:
    """
    Generate period tuples `(accrual_start, accrual_end, ref_start, ref_end, is_stub)`.
    """
    if frequency == 0:
        return [(issue_date, maturity_date, issue_date, maturity_date, False)]

    step_months = 12 // frequency
    is_front = stub_convention in (StubConvention.SHORT_FRONT, StubConvention.LONG_FRONT)
    is_long = stub_convention in (StubConvention.LONG_FRONT, StubConvention.LONG_BACK)

    if is_front:
        preserve_eom = eom_rule and is_end_of_month(maturity_date)
        dates_rev: List[date] = [maturity_date]
        k = 1
        while True:
            prev_d = add_months(maturity_date, -k * step_months, preserve_eom=preserve_eom)
            if prev_d <= issue_date:
                break
            dates_rev.append(prev_d)
            k += 1

        regular_prev = add_months(maturity_date, -k * step_months, preserve_eom=preserve_eom)
        has_stub = regular_prev < issue_date

        if has_stub and is_long and len(dates_rev) >= 2:
            # Merge the short front stub with the first full period
            dates_rev.pop()

        boundaries = [issue_date] + list(reversed(dates_rev))
        periods: List[Tuple[date, date, date, date, bool]] = []
        for idx in range(len(boundaries) - 1):
            s = boundaries[idx]
            e = boundaries[idx + 1]
            if idx == 0 and has_stub:
                if is_long:
                    periods.append((s, e, s, e, True))
                else:
                    notional_start = add_months(e, -step_months, preserve_eom=preserve_eom)
                    periods.append((s, e, notional_start, e, True))
            else:
                periods.append((s, e, s, e, False))
        return periods

    # Back stub: roll forward from issue_date
    preserve_eom = eom_rule and is_end_of_month(issue_date)
    dates_fwd: List[date] = [issue_date]
    k = 1
    while True:
        next_d = add_months(issue_date, k * step_months, preserve_eom=preserve_eom)
        if next_d >= maturity_date:
            break
        dates_fwd.append(next_d)
        k += 1

    regular_next = add_months(issue_date, k * step_months, preserve_eom=preserve_eom)
    has_stub = regular_next > maturity_date

    if has_stub and is_long and len(dates_fwd) >= 2:
        # Merge the last full period with the trailing short stub
        dates_fwd.pop()

    boundaries = dates_fwd + [maturity_date]
    periods = []
    last_idx = len(boundaries) - 2
    for idx in range(len(boundaries) - 1):
        s = boundaries[idx]
        e = boundaries[idx + 1]
        if idx == last_idx and has_stub:
            if is_long:
                periods.append((s, e, s, e, True))
            else:
                notional_end = add_months(s, step_months, preserve_eom=preserve_eom)
                periods.append((s, e, s, notional_end, True))
        else:
            periods.append((s, e, s, e, False))
    return periods


def _resolve_step_rate(bond: BondSpec, accrual_start: date) -> Decimal:
    rate = bond.coupon_rate
    if bond.coupon_steps:
        for step in sorted(bond.coupon_steps, key=lambda item: item.effective_date):
            if accrual_start >= step.effective_date:
                rate = step.annual_rate
    return rate


def generate_cashflow_schedule(
    bond: BondSpec,
    calendar: HolidayCalendar | None = None,
    forward_rate_fn: Callable[[date, date], Decimal] | None = None,
    valuation_date: date | None = None,
) -> List[CashFlow]:
    """
    Generate the complete deterministic cash-flow schedule from `issue_date` to `maturity_date`.
    """
    cal = calendar or HolidayCalendar()
    raw_periods = _generate_unadjusted_boundaries(
        issue_date=bond.issue_date,
        maturity_date=bond.maturity_date,
        frequency=bond.frequency,
        stub_convention=bond.stub_convention,
        eom_rule=bond.eom_rule,
    )

    is_front_stub = bond.stub_convention in (StubConvention.SHORT_FRONT, StubConvention.LONG_FRONT)

    # Pre-index amortization amounts onto matching payment dates
    amort_sorted = sorted(bond.amortization_schedule, key=lambda a: a.payment_date)
    amort_remaining = list(amort_sorted)

    notional_outstanding = bond.face_value
    cashflows: List[CashFlow] = []
    total_periods = len(raw_periods)

    for idx, (u_start, u_end, r_start, r_end, is_stub) in enumerate(raw_periods):
        pay_date = cal.adjust(u_end, bond.business_day_convention)
        if bond.accrual_adjusted:
            acc_start = (
                cal.adjust(u_start, bond.business_day_convention)
                if idx > 0
                else u_start
            )
            acc_end = pay_date
        else:
            acc_start = u_start
            acc_end = u_end

        if bond.bond_type == BondType.ZERO_COUPON:
            dcf = ZERO
            annual_coupon = ZERO
            coupon_amt = ZERO
        else:
            dcf = year_fraction(
                acc_start,
                acc_end,
                bond.day_count,
                frequency=bond.frequency,
                ref_start=r_start,
                ref_end=r_end,
                eom_rule=bond.eom_rule,
                is_front_stub=is_front_stub,
            )

            if bond.bond_type == BondType.FLOATING:
                if (
                    bond.fixing_rate is not None
                    and valuation_date is not None
                    and acc_start <= valuation_date < acc_end
                ):
                    index_rate = bond.fixing_rate
                elif forward_rate_fn is not None:
                    index_rate = forward_rate_fn(acc_start, acc_end)
                else:
                    index_rate = bond.coupon_rate

                eff_rate = FINANCIAL_CONTEXT.add(index_rate, bond.spread)
                if bond.floor_rate is not None and eff_rate < bond.floor_rate:
                    eff_rate = bond.floor_rate
                if bond.cap_rate is not None and eff_rate > bond.cap_rate:
                    eff_rate = bond.cap_rate
                annual_coupon = max(ZERO, eff_rate)
            else:
                annual_coupon = _resolve_step_rate(bond, acc_start)

            coupon_amt = q_price(
                FINANCIAL_CONTEXT.multiply(
                    FINANCIAL_CONTEXT.multiply(notional_outstanding, annual_coupon),
                    dcf,
                )
            )

        # Principal amortization / maturity redemption
        principal_amt = ZERO
        if idx == total_periods - 1:
            principal_amt = notional_outstanding
        elif amort_remaining:
            matched = []
            still_pending = []
            for a in amort_remaining:
                adj_amort_date = cal.adjust(a.payment_date, bond.business_day_convention)
                if adj_amort_date <= pay_date:
                    matched.append(a.principal_amount)
                else:
                    still_pending.append(a)
            amort_remaining = still_pending
            if matched:
                principal_amt = min(notional_outstanding, sum(matched, ZERO))

        principal_amt = q_price(principal_amt)
        total_amt = q_price(FINANCIAL_CONTEXT.add(coupon_amt, principal_amt))

        cashflows.append(
            CashFlow(
                period_index=idx + 1,
                accrual_start=acc_start,
                accrual_end=acc_end,
                payment_date=pay_date,
                ref_start=r_start,
                ref_end=r_end,
                notional_start=q_price(notional_outstanding),
                coupon_rate=annual_coupon,
                year_fraction=dcf,
                coupon_amount=coupon_amt,
                principal_amount=principal_amt,
                total_amount=total_amt,
                is_stub=is_stub,
            )
        )

        notional_outstanding = FINANCIAL_CONTEXT.subtract(notional_outstanding, principal_amt)
        if notional_outstanding < ZERO:
            notional_outstanding = ZERO

    return cashflows
