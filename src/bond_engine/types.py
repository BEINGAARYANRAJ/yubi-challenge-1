"""Immutable domain types, conventions, and deterministic Decimal arithmetic helpers."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Context, Decimal, ROUND_HALF_EVEN
from enum import Enum
from typing import Tuple

# Deterministic 28-digit fixed-precision context using banker's rounding.
FINANCIAL_CONTEXT = Context(prec=28, rounding=ROUND_HALF_EVEN)
ZERO = Decimal("0")
ONE = Decimal("1")
HUNDRED = Decimal("100")
BASIS_POINT = Decimal("0.0001")
PRICE_QUANT = Decimal("0.00000001")
RATE_QUANT = Decimal("0.0000000001")


def to_decimal(value: Decimal | int | float | str) -> Decimal:
    """Convert numeric inputs cleanly into deterministic Decimal values."""
    if isinstance(value, Decimal):
        return +value
    if isinstance(value, (int, str)):
        return Decimal(value)
    if isinstance(value, float):
        return Decimal(str(value))
    raise TypeError(f"Unsupported numeric type: {type(value)!r}")


def q_price(value: Decimal) -> Decimal:
    """Quantize monetary/price outputs to 8 decimal places."""
    return value.quantize(PRICE_QUANT, rounding=ROUND_HALF_EVEN)


def q_rate(value: Decimal) -> Decimal:
    """Quantize rate/yield/fraction outputs to 10 decimal places."""
    return value.quantize(RATE_QUANT, rounding=ROUND_HALF_EVEN)


class DayCountConvention(str, Enum):
    ACT_360 = "ACT/360"
    ACT_365F = "ACT/365F"
    ACT_ACT_ISDA = "ACT/ACT_ISDA"
    ACT_ACT_ICMA = "ACT/ACT_ICMA"
    THIRTY_360_US = "30/360_US"
    THIRTY_E_360 = "30E/360"


class BusinessDayConvention(str, Enum):
    UNADJUSTED = "UNADJUSTED"
    FOLLOWING = "FOLLOWING"
    MODIFIED_FOLLOWING = "MODIFIED_FOLLOWING"
    PRECEDING = "PRECEDING"
    MODIFIED_PRECEDING = "MODIFIED_PRECEDING"


class StubConvention(str, Enum):
    SHORT_FRONT = "SHORT_FRONT"
    LONG_FRONT = "LONG_FRONT"
    SHORT_BACK = "SHORT_BACK"
    LONG_BACK = "LONG_BACK"


class BondType(str, Enum):
    FIXED = "FIXED"
    ZERO_COUPON = "ZERO_COUPON"
    FLOATING = "FLOATING"
    STEP_UP = "STEP_UP"
    AMORTIZING = "AMORTIZING"


class OptionType(str, Enum):
    CALL = "CALL"
    PUT = "PUT"


@dataclass(frozen=True, slots=True)
class CouponStep:
    """Coupon rate step effective on or after `effective_date`."""

    effective_date: date
    annual_rate: Decimal

    def __post_init__(self) -> None:
        object.__setattr__(self, "annual_rate", to_decimal(self.annual_rate))
        if self.annual_rate < ZERO:
            raise ValueError("Step coupon annual_rate must be non-negative")


@dataclass(frozen=True, slots=True)
class AmortizationStep:
    """Scheduled principal redemption occurring on `payment_date`."""

    payment_date: date
    principal_amount: Decimal

    def __post_init__(self) -> None:
        object.__setattr__(self, "principal_amount", to_decimal(self.principal_amount))
        if self.principal_amount <= ZERO:
            raise ValueError("Amortization principal_amount must be positive")


@dataclass(frozen=True, slots=True)
class OptionScheduleItem:
    """Embedded call or put exercise point."""

    exercise_date: date
    strike_price: Decimal  # Per 100 face or in currency units matching face_value
    option_type: OptionType = OptionType.CALL

    def __post_init__(self) -> None:
        object.__setattr__(self, "strike_price", to_decimal(self.strike_price))
        if self.strike_price <= ZERO:
            raise ValueError("Option strike_price must be positive")


@dataclass(frozen=True, slots=True)
class BondSpec:
    """Immutable bond term-sheet specification."""

    bond_id: str
    issue_date: date
    maturity_date: date
    face_value: Decimal = Decimal("100")
    coupon_rate: Decimal = Decimal("0")
    frequency: int = 2  # 0=zero-coupon, 1=annual, 2=semi-annual, 4=quarterly, 12=monthly
    bond_type: BondType = BondType.FIXED
    day_count: DayCountConvention = DayCountConvention.ACT_ACT_ICMA
    business_day_convention: BusinessDayConvention = BusinessDayConvention.MODIFIED_FOLLOWING
    stub_convention: StubConvention = StubConvention.SHORT_FRONT
    eom_rule: bool = True
    accrual_adjusted: bool = False
    settlement_days: int = 2
    ex_dividend_days: int = 0
    # Floating rate fields
    spread: Decimal = Decimal("0")
    floor_rate: Decimal | None = None
    cap_rate: Decimal | None = None
    fixing_rate: Decimal | None = None
    # Complex schedules
    coupon_steps: Tuple[CouponStep, ...] = ()
    amortization_schedule: Tuple[AmortizationStep, ...] = ()
    option_schedule: Tuple[OptionScheduleItem, ...] = ()
    credit_sector: str = "IG_CORP"

    def __post_init__(self) -> None:
        if not self.bond_id:
            raise ValueError("bond_id must be non-empty")
        if self.maturity_date <= self.issue_date:
            raise ValueError(
                f"maturity_date ({self.maturity_date}) must be after issue_date ({self.issue_date})"
            )
        object.__setattr__(self, "face_value", to_decimal(self.face_value))
        object.__setattr__(self, "coupon_rate", to_decimal(self.coupon_rate))
        object.__setattr__(self, "spread", to_decimal(self.spread))
        if self.floor_rate is not None:
            object.__setattr__(self, "floor_rate", to_decimal(self.floor_rate))
        if self.cap_rate is not None:
            object.__setattr__(self, "cap_rate", to_decimal(self.cap_rate))
        if self.fixing_rate is not None:
            object.__setattr__(self, "fixing_rate", to_decimal(self.fixing_rate))

        if self.face_value <= ZERO:
            raise ValueError("face_value must be positive")
        if self.coupon_rate < ZERO:
            raise ValueError("coupon_rate must be non-negative")
        if self.frequency not in (0, 1, 2, 4, 12):
            raise ValueError(f"Unsupported coupon frequency: {self.frequency}")
        if self.bond_type == BondType.ZERO_COUPON and (self.frequency != 0 or self.coupon_rate != ZERO):
            raise ValueError("ZERO_COUPON bonds must have frequency=0 and coupon_rate=0")
        if self.bond_type != BondType.ZERO_COUPON and self.frequency == 0:
            raise ValueError("Coupon-bearing bonds must have frequency in {1, 2, 4, 12}")
        if (
            self.floor_rate is not None
            and self.cap_rate is not None
            and self.floor_rate > self.cap_rate
        ):
            raise ValueError("floor_rate cannot exceed cap_rate")
        if self.settlement_days < 0 or self.ex_dividend_days < 0:
            raise ValueError("settlement_days and ex_dividend_days must be non-negative")

        if self.amortization_schedule:
            total_amort = sum((a.principal_amount for a in self.amortization_schedule), ZERO)
            if total_amort > self.face_value:
                raise ValueError(
                    f"Total amortization ({total_amort}) exceeds face_value ({self.face_value})"
                )
            for a in self.amortization_schedule:
                if a.payment_date <= self.issue_date or a.payment_date > self.maturity_date:
                    raise ValueError("Amortization date outside (issue_date, maturity_date]")


@dataclass(frozen=True, slots=True)
class CashFlow:
    """Single deterministic cash-flow period entry."""

    period_index: int
    accrual_start: date
    accrual_end: date
    payment_date: date
    ref_start: date
    ref_end: date
    notional_start: Decimal
    coupon_rate: Decimal
    year_fraction: Decimal
    coupon_amount: Decimal
    principal_amount: Decimal
    total_amount: Decimal
    is_stub: bool = False


@dataclass(frozen=True, slots=True)
class PricingResult:
    """Complete deterministic valuation and risk output for a bond."""

    bond_id: str
    valuation_date: date
    settlement_date: date
    dirty_price: Decimal
    clean_price: Decimal
    accrued_interest: Decimal
    ytm: Decimal
    macaulay_duration: Decimal
    modified_duration: Decimal
    dv01: Decimal
    convexity: Decimal
    z_spread: Decimal | None = None
    yield_to_worst: Decimal | None = None
    worst_workout_date: date | None = None
    cashflow_count: int = 0
    computed_at: datetime | None = field(default=None, compare=False)
