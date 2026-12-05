"""Price elasticity of demand, order-book clearing, and issuance impact analytics."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Protocol, Sequence, Tuple

from bond_engine.market_data import MarketSnapshot
from bond_engine.pricing import _brent_solve, _decimal_pow, price_bond
from bond_engine.types import (
    BondSpec,
    FINANCIAL_CONTEXT,
    ONE,
    ZERO,
    q_price,
    q_rate,
    to_decimal,
)


class DemandCurve(Protocol):
    """Protocol for downward-sloping bond demand schedules."""

    def quantity_at_price(self, price: Decimal) -> Decimal: ...

    def point_elasticity(self, price: Decimal) -> Decimal: ...


@dataclass(frozen=True, slots=True)
class ConstantElasticityDemand:
    """Isoelastic demand function: Q(P) = Q_0 * (P / P_0)^epsilon, with epsilon <= 0."""

    reference_price: Decimal
    reference_quantity: Decimal
    elasticity: Decimal

    def __post_init__(self) -> None:
        p0 = to_decimal(self.reference_price)
        q0 = to_decimal(self.reference_quantity)
        eps = to_decimal(self.elasticity)
        if p0 <= ZERO or q0 <= ZERO:
            raise ValueError("reference_price and reference_quantity must be positive")
        if eps > ZERO:
            raise ValueError("Price elasticity of demand must be <= 0 (law of demand)")
        object.__setattr__(self, "reference_price", p0)
        object.__setattr__(self, "reference_quantity", q0)
        object.__setattr__(self, "elasticity", eps)

    def quantity_at_price(self, price: Decimal) -> Decimal:
        p = to_decimal(price)
        if p <= ZERO:
            raise ValueError("Price must be strictly positive")
        ratio = FINANCIAL_CONTEXT.divide(p, self.reference_price)
        return FINANCIAL_CONTEXT.multiply(
            self.reference_quantity,
            _decimal_pow(ratio, self.elasticity),
        )

    def point_elasticity(self, price: Decimal) -> Decimal:
        _ = to_decimal(price)
        return self.elasticity


@dataclass(frozen=True, slots=True)
class LogisticDemandCurve:
    """Institutional book-building sigmoid demand: Q(P) = Q_max / (1 + exp(k * (P - P_mid)))."""

    max_quantity: Decimal
    midpoint_price: Decimal
    steepness: Decimal  # k > 0

    def __post_init__(self) -> None:
        qmax = to_decimal(self.max_quantity)
        pmid = to_decimal(self.midpoint_price)
        k = to_decimal(self.steepness)
        if qmax <= ZERO or pmid <= ZERO or k <= ZERO:
            raise ValueError("max_quantity, midpoint_price, and steepness must be positive")
        object.__setattr__(self, "max_quantity", qmax)
        object.__setattr__(self, "midpoint_price", pmid)
        object.__setattr__(self, "steepness", k)

    def quantity_at_price(self, price: Decimal) -> Decimal:
        p = to_decimal(price)
        if p <= ZERO:
            raise ValueError("Price must be strictly positive")
        arg = FINANCIAL_CONTEXT.multiply(
            self.steepness,
            FINANCIAL_CONTEXT.subtract(p, self.midpoint_price),
        )
        # Guard against overflow in exp for extreme prices
        if arg > Decimal("60"):
            return ZERO
        if arg < Decimal("-60"):
            return self.max_quantity
        denom = FINANCIAL_CONTEXT.add(ONE, FINANCIAL_CONTEXT.exp(arg))
        return FINANCIAL_CONTEXT.divide(self.max_quantity, denom)

    def point_elasticity(self, price: Decimal) -> Decimal:
        p = to_decimal(price)
        q = self.quantity_at_price(p)
        if q <= ZERO:
            return ZERO
        frac = FINANCIAL_CONTEXT.divide(q, self.max_quantity)
        # epsilon(P) = -k * P * (1 - Q(P) / Q_max)
        return -FINANCIAL_CONTEXT.multiply(
            FINANCIAL_CONTEXT.multiply(self.steepness, p),
            FINANCIAL_CONTEXT.subtract(ONE, frac),
        )


@dataclass(frozen=True, slots=True)
class OrderTranche:
    """Single institutional limit-bid tranche."""

    bidder_id: str
    limit_price: Decimal
    quantity: Decimal

    def __post_init__(self) -> None:
        p = to_decimal(self.limit_price)
        q = to_decimal(self.quantity)
        if p <= ZERO or q <= ZERO:
            raise ValueError("OrderTranche limit_price and quantity must be positive")
        object.__setattr__(self, "limit_price", p)
        object.__setattr__(self, "quantity", q)


@dataclass(frozen=True, slots=True)
class OrderBookDemand:
    """Piecewise-linear demand aggregator constructed from institutional limit-bid tranches."""

    tranches: Tuple[OrderTranche, ...]
    price_band: Decimal = Decimal("0.25")  # Smoothing half-width per limit price

    def __post_init__(self) -> None:
        if not self.tranches:
            raise ValueError("OrderBookDemand requires at least one tranche")
        sorted_tranches = tuple(sorted(self.tranches, key=lambda t: t.limit_price, reverse=True))
        object.__setattr__(self, "tranches", sorted_tranches)
        band = to_decimal(self.price_band)
        if band <= ZERO:
            raise ValueError("price_band must be positive")
        object.__setattr__(self, "price_band", band)

    def quantity_at_price(self, price: Decimal) -> Decimal:
        """Continuous monotone piecewise-linear cumulative demand at `price`."""
        p = to_decimal(price)
        if p <= ZERO:
            raise ValueError("Price must be strictly positive")
        total = ZERO
        two_band = FINANCIAL_CONTEXT.multiply(Decimal("2"), self.price_band)
        for tr in self.tranches:
            lo = tr.limit_price - self.price_band
            hi = tr.limit_price + self.price_band
            if p <= lo:
                total = FINANCIAL_CONTEXT.add(total, tr.quantity)
            elif p < hi:
                weight = FINANCIAL_CONTEXT.divide(hi - p, two_band)
                total = FINANCIAL_CONTEXT.add(total, FINANCIAL_CONTEXT.multiply(tr.quantity, weight))
        return total

    def point_elasticity(self, price: Decimal) -> Decimal:
        p = to_decimal(price)
        q = self.quantity_at_price(p)
        if q <= ZERO:
            return ZERO
        two_band = FINANCIAL_CONTEXT.multiply(Decimal("2"), self.price_band)
        dq_dp = ZERO
        for tr in self.tranches:
            lo = tr.limit_price - self.price_band
            hi = tr.limit_price + self.price_band
            if lo < p < hi:
                dq_dp = FINANCIAL_CONTEXT.subtract(
                    dq_dp,
                    FINANCIAL_CONTEXT.divide(tr.quantity, two_band),
                )
        return FINANCIAL_CONTEXT.divide(FINANCIAL_CONTEXT.multiply(dq_dp, p), q)


def arc_price_elasticity(
    demand: DemandCurve,
    price_low: Decimal,
    price_high: Decimal,
) -> Decimal:
    """Midpoint (arc) price elasticity of demand between two price levels."""
    p1 = to_decimal(price_low)
    p2 = to_decimal(price_high)
    if p1 <= ZERO or p2 <= ZERO or p1 == p2:
        raise ValueError("price_low and price_high must be positive and distinct")
    q1 = demand.quantity_at_price(p1)
    q2 = demand.quantity_at_price(p2)
    q_mid = (q1 + q2) / Decimal("2")
    p_mid = (p1 + p2) / Decimal("2")
    if q_mid == ZERO:
        return ZERO
    pct_dq = FINANCIAL_CONTEXT.divide(q2 - q1, q_mid)
    pct_dp = FINANCIAL_CONTEXT.divide(p2 - p1, p_mid)
    return FINANCIAL_CONTEXT.divide(pct_dq, pct_dp)


@dataclass(frozen=True, slots=True)
class ClearingResult:
    """Market-clearing equilibrium & issuance impact report."""

    bond_id: str
    target_supply: Decimal
    clearing_clean_price: Decimal
    clearing_dirty_price: Decimal
    clearing_ytm: Decimal
    cleared_quantity: Decimal
    issuance_proceeds: Decimal
    point_price_elasticity: Decimal
    yield_elasticity: Decimal
    supply_shock_10pct_price_impact: Decimal


def solve_market_clearing(
    demand: DemandCurve,
    target_supply: Decimal,
    bond: BondSpec,
    market: MarketSnapshot,
    *,
    settlement_date: date | None = None,
    min_price: Decimal = Decimal("40"),
    max_price: Decimal = Decimal("160"),
) -> ClearingResult:
    """
    Solve clean clearing price P* where Q(P*) = target_supply, then price bond risk & yield.
    """
    supply = to_decimal(target_supply)
    if supply <= ZERO:
        raise ValueError("target_supply must be positive")
    lo = to_decimal(min_price)
    hi = to_decimal(max_price)

    def _solve_for_supply(target: Decimal) -> Decimal:
        a, b = lo, hi
        # Expand bracket downward/upward for unbounded smooth curves
        for _ in range(8):
            if demand.quantity_at_price(a) >= target:
                break
            next_a = a / Decimal("2")
            if next_a <= Decimal("0.01"):
                break
            a = next_a
        for _ in range(8):
            if demand.quantity_at_price(b) <= target:
                break
            b = b * Decimal("2")

        q_a = demand.quantity_at_price(a)
        q_b = demand.quantity_at_price(b)
        if q_a <= target:
            return a
        if q_b >= target:
            return b
        return _brent_solve(
            lambda p: demand.quantity_at_price(p) - target,
            a,
            b,
            tol=Decimal("1e-10"),
        )

    clearing_price = _solve_for_supply(supply)

    pricing = price_bond(
        bond,
        market,
        settlement_date=settlement_date,
        market_clean_price=clearing_price,
        include_ytw=False,
    )
    cleared_qty = min(supply, demand.quantity_at_price(clearing_price))
    eps_p = demand.point_elasticity(clearing_price)

    # Yield elasticity: dQ/Q / (dy/y) = -eps_p * (P_clean / P_dirty or 1) * ModDur * y
    eps_y = -FINANCIAL_CONTEXT.multiply(
        FINANCIAL_CONTEXT.multiply(eps_p, pricing.modified_duration),
        pricing.ytm,
    )

    # 10% supply expansion price impact
    shock_supply = FINANCIAL_CONTEXT.multiply(supply, Decimal("1.10"))
    shock_price = _solve_for_supply(shock_supply)
    price_impact = shock_price - clearing_price
    proceeds = FINANCIAL_CONTEXT.multiply(clearing_price, cleared_qty)

    return ClearingResult(
        bond_id=bond.bond_id,
        target_supply=q_price(supply),
        clearing_clean_price=q_price(clearing_price),
        clearing_dirty_price=pricing.dirty_price,
        clearing_ytm=pricing.ytm,
        cleared_quantity=q_price(cleared_qty),
        issuance_proceeds=q_price(proceeds),
        point_price_elasticity=q_rate(eps_p),
        yield_elasticity=q_rate(eps_y),
        supply_shock_10pct_price_impact=q_price(price_impact),
    )
