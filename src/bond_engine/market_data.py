"""Market data structures, curve interpolation, and validation invariants."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Dict, Mapping, Tuple

from bond_engine.calendar import HolidayCalendar
from bond_engine.daycount import year_fraction
from bond_engine.types import (
    DayCountConvention,
    FINANCIAL_CONTEXT,
    ONE,
    ZERO,
    to_decimal,
)


class CurveInterpolation(str, Enum):
    LOG_LINEAR_DF = "LOG_LINEAR_DF"
    LINEAR_ZERO = "LINEAR_ZERO"


@dataclass(frozen=True, slots=True)
class CurvePoint:
    tenor_years: Decimal
    zero_rate: Decimal  # Continuously compounded annual rate

    def __post_init__(self) -> None:
        t = to_decimal(self.tenor_years)
        r = to_decimal(self.zero_rate)
        if t <= ZERO:
            raise ValueError(f"Curve tenor_years must be strictly positive, got {t}")
        object.__setattr__(self, "tenor_years", t)
        object.__setattr__(self, "zero_rate", r)


@dataclass(frozen=True, slots=True)
class YieldCurve:
    """Deterministic zero-rate / discount-factor curve."""

    curve_id: str
    points: Tuple[CurvePoint, ...]
    interpolation: CurveInterpolation = CurveInterpolation.LOG_LINEAR_DF
    day_count: DayCountConvention = DayCountConvention.ACT_365F

    def __post_init__(self) -> None:
        if not self.points:
            raise ValueError("YieldCurve requires at least one CurvePoint")
        sorted_pts = tuple(sorted(self.points, key=lambda p: p.tenor_years))
        for idx in range(len(sorted_pts) - 1):
            if sorted_pts[idx].tenor_years == sorted_pts[idx + 1].tenor_years:
                raise ValueError(f"Duplicate tenor_years in curve: {sorted_pts[idx].tenor_years}")
        object.__setattr__(self, "points", sorted_pts)

    def zero_rate(self, tenor_years: Decimal) -> Decimal:
        """Continuous zero rate at `tenor_years` (flat extrapolation at ends)."""
        t = to_decimal(tenor_years)
        if t <= ZERO:
            return self.points[0].zero_rate

        pts = self.points
        if t <= pts[0].tenor_years:
            return pts[0].zero_rate
        if t >= pts[-1].tenor_years:
            return pts[-1].zero_rate

        # Binary search for bracketing interval
        lo, hi = 0, len(pts) - 1
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if pts[mid].tenor_years <= t:
                lo = mid
            else:
                hi = mid

        p0, p1 = pts[lo], pts[hi]
        dt = FINANCIAL_CONTEXT.subtract(p1.tenor_years, p0.tenor_years)
        w = FINANCIAL_CONTEXT.divide(FINANCIAL_CONTEXT.subtract(t, p0.tenor_years), dt)

        if self.interpolation == CurveInterpolation.LINEAR_ZERO:
            diff = FINANCIAL_CONTEXT.subtract(p1.zero_rate, p0.zero_rate)
            return FINANCIAL_CONTEXT.add(p0.zero_rate, FINANCIAL_CONTEXT.multiply(w, diff))

        # LOG_LINEAR_DF: ln(DF(t)) = -r(t)*t interpolated linearly in t
        ln_df0 = -FINANCIAL_CONTEXT.multiply(p0.zero_rate, p0.tenor_years)
        ln_df1 = -FINANCIAL_CONTEXT.multiply(p1.zero_rate, p1.tenor_years)
        ln_df = FINANCIAL_CONTEXT.add(
            ln_df0,
            FINANCIAL_CONTEXT.multiply(w, FINANCIAL_CONTEXT.subtract(ln_df1, ln_df0)),
        )
        return -FINANCIAL_CONTEXT.divide(ln_df, t)

    def discount_factor(self, tenor_years: Decimal) -> Decimal:
        t = to_decimal(tenor_years)
        if t <= ZERO:
            return ONE
        r = self.zero_rate(t)
        return FINANCIAL_CONTEXT.exp(-FINANCIAL_CONTEXT.multiply(r, t))

    def forward_rate(self, t1: Decimal, t2: Decimal) -> Decimal:
        """Continuously compounded forward rate over [t1, t2]."""
        t1_d = to_decimal(t1)
        t2_d = to_decimal(t2)
        if t2_d <= t1_d:
            return self.zero_rate(t1_d)
        r1 = self.zero_rate(t1_d)
        r2 = self.zero_rate(t2_d)
        numer = FINANCIAL_CONTEXT.subtract(
            FINANCIAL_CONTEXT.multiply(r2, t2_d),
            FINANCIAL_CONTEXT.multiply(r1, t1_d),
        )
        return FINANCIAL_CONTEXT.divide(numer, FINANCIAL_CONTEXT.subtract(t2_d, t1_d))

    def simple_forward_rate(self, valuation_date: date, start: date, end: date, dc: DayCountConvention) -> Decimal:
        """Simple annualized forward rate over `[max(start, valuation_date), end]` for FRN projection."""
        if end <= valuation_date:
            return self.points[0].zero_rate
        eff_start = start if start > valuation_date else valuation_date
        t_start = year_fraction(valuation_date, eff_start, self.day_count) if eff_start > valuation_date else ZERO
        t_end = year_fraction(valuation_date, end, self.day_count)
        if t_end <= t_start:
            return self.zero_rate(t_end)
        df_start = self.discount_factor(t_start)
        df_end = self.discount_factor(t_end)
        alpha = year_fraction(eff_start, end, dc)
        if alpha <= ZERO:
            return ZERO
        ratio = FINANCIAL_CONTEXT.divide(df_start, df_end)
        return FINANCIAL_CONTEXT.divide(FINANCIAL_CONTEXT.subtract(ratio, ONE), alpha)


@dataclass(frozen=True, slots=True)
class SpreadCurve:
    """Piecewise-linear credit spread curve (in decimal rate, e.g. 0.015 = 150 bps)."""

    sector: str
    points: Tuple[CurvePoint, ...]

    def __post_init__(self) -> None:
        if not self.points:
            raise ValueError("SpreadCurve requires at least one CurvePoint")
        sorted_pts = tuple(sorted(self.points, key=lambda p: p.tenor_years))
        object.__setattr__(self, "points", sorted_pts)

    def spread(self, tenor_years: Decimal) -> Decimal:
        t = to_decimal(tenor_years)
        pts = self.points
        if t <= pts[0].tenor_years:
            return pts[0].zero_rate
        if t >= pts[-1].tenor_years:
            return pts[-1].zero_rate

        lo, hi = 0, len(pts) - 1
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if pts[mid].tenor_years <= t:
                lo = mid
            else:
                hi = mid
        p0, p1 = pts[lo], pts[hi]
        w = FINANCIAL_CONTEXT.divide(
            FINANCIAL_CONTEXT.subtract(t, p0.tenor_years),
            FINANCIAL_CONTEXT.subtract(p1.tenor_years, p0.tenor_years),
        )
        return FINANCIAL_CONTEXT.add(
            p0.zero_rate,
            FINANCIAL_CONTEXT.multiply(w, FINANCIAL_CONTEXT.subtract(p1.zero_rate, p0.zero_rate)),
        )


@dataclass(frozen=True, slots=True)
class MarketSnapshot:
    """Validated immutable market data snapshot."""

    valuation_date: date
    as_of_timestamp: datetime
    benchmark_curve: YieldCurve
    spread_curves: Mapping[str, SpreadCurve] = field(default_factory=dict)
    calendar: HolidayCalendar = field(default_factory=HolidayCalendar)
    max_staleness_seconds: int = 86400

    def validate_freshness(self, reference_time: datetime | None = None) -> None:
        if reference_time is None:
            return
        age = (reference_time - self.as_of_timestamp).total_seconds()
        if age > self.max_staleness_seconds:
            raise ValueError(
                f"Stale market snapshot: age={age:.1f}s exceeds max_staleness_seconds={self.max_staleness_seconds}"
            )

    def total_discount_factor(
        self,
        payment_date: date,
        sector: str = "IG_CORP",
        z_spread: Decimal = ZERO,
    ) -> Decimal:
        if payment_date <= self.valuation_date:
            return ONE
        t = year_fraction(self.valuation_date, payment_date, self.benchmark_curve.day_count)
        r_bench = self.benchmark_curve.zero_rate(t)
        spread_curve = self.spread_curves.get(sector)
        r_spread = spread_curve.spread(t) if spread_curve is not None else ZERO
        total_rate = FINANCIAL_CONTEXT.add(
            FINANCIAL_CONTEXT.add(r_bench, r_spread),
            to_decimal(z_spread),
        )
        return FINANCIAL_CONTEXT.exp(-FINANCIAL_CONTEXT.multiply(total_rate, t))

    def build_forward_rate_fn(self, dc: DayCountConvention):
        def _fwd(start: date, end: date) -> Decimal:
            return self.benchmark_curve.simple_forward_rate(self.valuation_date, start, end, dc)

        return _fwd
