"""Deterministic bond valuation, YTM solver, risk analytics, and Yield-to-Worst."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Callable, List, Sequence, Tuple

from bond_engine.daycount import year_fraction
from bond_engine.market_data import MarketSnapshot
from bond_engine.schedule import generate_cashflow_schedule
from bond_engine.types import (
    BASIS_POINT,
    BondSpec,
    BondType,
    CashFlow,
    DayCountConvention,
    FINANCIAL_CONTEXT,
    ONE,
    OptionType,
    PricingResult,
    StubConvention,
    ZERO,
    q_price,
    q_rate,
    to_decimal,
)

SOLVER_TOL = Decimal("1e-12")
TWO = Decimal("2")


def compute_settlement_date(bond: BondSpec, valuation_date: date, market: MarketSnapshot) -> date:
    """Compute T+N settlement date using the market holiday calendar."""
    return market.calendar.add_business_days(valuation_date, bond.settlement_days)


def compute_accrued_interest(
    bond: BondSpec,
    schedule: Sequence[CashFlow],
    settlement_date: date,
) -> Decimal:
    """Compute exact accrued interest at `settlement_date` (supports ex-dividend windows)."""
    if bond.bond_type == BondType.ZERO_COUPON or not schedule:
        return ZERO

    is_front = bond.stub_convention in (StubConvention.SHORT_FRONT, StubConvention.LONG_FRONT)

    for cf in schedule:
        if cf.accrual_start <= settlement_date < cf.accrual_end:
            # Ex-dividend check: seller forfeits next coupon if settled in ex-div window
            if bond.ex_dividend_days > 0:
                ex_div_cutoff = cf.payment_date - timedelta(days=bond.ex_dividend_days)
                if settlement_date >= ex_div_cutoff:
                    neg_dcf = year_fraction(
                        settlement_date,
                        cf.accrual_end,
                        bond.day_count,
                        frequency=bond.frequency,
                        ref_start=cf.ref_start,
                        ref_end=cf.ref_end,
                        eom_rule=bond.eom_rule,
                        is_front_stub=is_front,
                    )
                    return -q_price(
                        FINANCIAL_CONTEXT.multiply(
                            FINANCIAL_CONTEXT.multiply(cf.notional_start, cf.coupon_rate),
                            neg_dcf,
                        )
                    )

            dcf = year_fraction(
                cf.accrual_start,
                settlement_date,
                bond.day_count,
                frequency=bond.frequency,
                ref_start=cf.ref_start,
                ref_end=cf.ref_end,
                eom_rule=bond.eom_rule,
                is_front_stub=is_front,
            )
            return q_price(
                FINANCIAL_CONTEXT.multiply(
                    FINANCIAL_CONTEXT.multiply(cf.notional_start, cf.coupon_rate),
                    dcf,
                )
            )

    return ZERO


def _future_cashflows(schedule: Sequence[CashFlow], settlement_date: date) -> List[CashFlow]:
    return [cf for cf in schedule if cf.payment_date > settlement_date]


def _period_exponent_for_first_cf(
    first_cf: CashFlow,
    settlement_date: date,
    bond: BondSpec,
) -> Decimal:
    """Fractional period exponent `w` from settlement_date to first future coupon."""
    if settlement_date <= first_cf.accrual_start:
        # Forward-settling before accrual start
        full_days = Decimal(max(1, (first_cf.accrual_end - first_cf.accrual_start).days))
        rem_days = Decimal((first_cf.accrual_end - settlement_date).days)
        return FINANCIAL_CONTEXT.divide(rem_days, full_days)

    is_front = bond.stub_convention in (StubConvention.SHORT_FRONT, StubConvention.LONG_FRONT)
    full_dcf = first_cf.year_fraction
    if full_dcf > ZERO and settlement_date <= first_cf.accrual_end:
        rem_dcf = year_fraction(
            settlement_date,
            first_cf.accrual_end,
            bond.day_count,
            frequency=bond.frequency,
            ref_start=first_cf.ref_start,
            ref_end=first_cf.ref_end,
            eom_rule=bond.eom_rule,
            is_front_stub=is_front,
        )
        if rem_dcf == ZERO and settlement_date < first_cf.payment_date:
            # Payment rolled after accrual_end due to business-day adjustment
            return ZERO
        ratio = FINANCIAL_CONTEXT.divide(rem_dcf, full_dcf)
        # Scale by (full_dcf * freq) so long/short stubs preserve true fractional periods
        return FINANCIAL_CONTEXT.multiply(ratio, FINANCIAL_CONTEXT.multiply(full_dcf, Decimal(bond.frequency)))

    total_days = Decimal(max(1, (first_cf.accrual_end - first_cf.accrual_start).days))
    rem_days = Decimal(max(0, (first_cf.payment_date - settlement_date).days))
    return FINANCIAL_CONTEXT.divide(rem_days, total_days)


def _cashflow_exponents(
    future_cfs: Sequence[CashFlow],
    settlement_date: date,
    bond: BondSpec,
) -> Tuple[List[Decimal], int]:
    """Return `(exponents, effective_frequency)` for yield compounding."""
    if not future_cfs:
        return [], max(1, bond.frequency)

    if bond.frequency == 0:
        exps = [
            year_fraction(settlement_date, cf.payment_date, bond.day_count)
            for cf in future_cfs
        ]
        return exps, 1

    freq = bond.frequency
    freq_dec = Decimal(freq)
    w0 = _period_exponent_for_first_cf(future_cfs[0], settlement_date, bond)
    exps = [w0]
    cur = w0
    for idx in range(1, len(future_cfs)):
        cf = future_cfs[idx]
        if cf.is_stub:
            cur = FINANCIAL_CONTEXT.add(cur, FINANCIAL_CONTEXT.multiply(cf.year_fraction, freq_dec))
        else:
            cur = FINANCIAL_CONTEXT.add(cur, ONE)
        exps.append(cur)
    return exps, freq


def _decimal_pow(base: Decimal, exp: Decimal) -> Decimal:
    """Deterministic positive base power: `base ** exp` via `exp(exp * ln(base))`."""
    if base <= ZERO:
        raise ValueError(f"Base must be strictly positive for fractional power, got {base}")
    if exp == ZERO:
        return ONE
    if exp == exp.to_integral_value():
        return FINANCIAL_CONTEXT.power(base, int(exp))
    return FINANCIAL_CONTEXT.exp(FINANCIAL_CONTEXT.multiply(exp, FINANCIAL_CONTEXT.ln(base)))


def price_analytics_from_yield(
    future_cfs: Sequence[CashFlow],
    exponents: Sequence[Decimal],
    freq_eff: int,
    annual_yield: Decimal,
) -> Tuple[Decimal, Decimal, Decimal, Decimal]:
    """
    Compute `(dirty_price, dP_dy, macaulay_duration, convexity)` at `annual_yield`.
    """
    y = to_decimal(annual_yield)
    f_dec = Decimal(freq_eff)
    one_plus_r = FINANCIAL_CONTEXT.add(ONE, FINANCIAL_CONTEXT.divide(y, f_dec))
    if one_plus_r <= ZERO:
        raise ValueError(f"Yield {y} implies non-positive compounding base {one_plus_r}")

    dirty = ZERO
    dp_dy = ZERO
    weighted_time = ZERO
    d2p_dy2 = ZERO

    f_sq = FINANCIAL_CONTEXT.multiply(f_dec, f_dec)
    one_plus_r_sq = FINANCIAL_CONTEXT.multiply(one_plus_r, one_plus_r)
    step_df = FINANCIAL_CONTEXT.divide(ONE, one_plus_r)
    prev_exp: Decimal | None = None
    prev_df: Decimal | None = None

    for cf, n_exp in zip(future_cfs, exponents):
        if prev_exp is not None and prev_df is not None and (n_exp - prev_exp) == ONE:
            df = FINANCIAL_CONTEXT.multiply(prev_df, step_df)
        else:
            df = _decimal_pow(one_plus_r, -n_exp)
        prev_exp = n_exp
        prev_df = df

        pv = FINANCIAL_CONTEXT.multiply(cf.total_amount, df)
        dirty = FINANCIAL_CONTEXT.add(dirty, pv)

        t_years = FINANCIAL_CONTEXT.divide(n_exp, f_dec)
        weighted_time = FINANCIAL_CONTEXT.add(weighted_time, FINANCIAL_CONTEXT.multiply(pv, t_years))

        # d(PV)/dy = -PV * (n_exp / f) / (1 + y/f)
        term1 = FINANCIAL_CONTEXT.divide(FINANCIAL_CONTEXT.multiply(pv, t_years), one_plus_r)
        dp_dy = FINANCIAL_CONTEXT.subtract(dp_dy, term1)

        # d2(PV)/dy2 = PV * n_exp * (n_exp + 1) / (f^2 * (1 + y/f)^2)
        n_plus_1 = FINANCIAL_CONTEXT.add(n_exp, ONE)
        num2 = FINANCIAL_CONTEXT.multiply(pv, FINANCIAL_CONTEXT.multiply(n_exp, n_plus_1))
        den2 = FINANCIAL_CONTEXT.multiply(f_sq, one_plus_r_sq)
        d2p_dy2 = FINANCIAL_CONTEXT.add(d2p_dy2, FINANCIAL_CONTEXT.divide(num2, den2))

    if dirty <= ZERO:
        return dirty, dp_dy, ZERO, ZERO

    mac_dur = FINANCIAL_CONTEXT.divide(weighted_time, dirty)
    convexity = FINANCIAL_CONTEXT.divide(d2p_dy2, dirty)
    return dirty, dp_dy, mac_dur, convexity


def _brent_solve(
    fn: Callable[[Decimal], Decimal],
    lo: Decimal,
    hi: Decimal,
    tol: Decimal = SOLVER_TOL,
    max_iter: int = 120,
) -> Decimal:
    """Deterministic safeguarded Brent/bisection root finder on `[lo, hi]`."""
    a, b = lo, hi
    fa, fb = fn(a), fn(b)
    if fa == ZERO:
        return a
    if fb == ZERO:
        return b
    if fa * fb > ZERO:
        raise ValueError(f"Root not bracketed on [{lo}, {hi}]: f(lo)={fa}, f(hi)={fb}")

    c, fc = a, fa
    d = b - a
    e = d

    for _ in range(max_iter):
        if fb == ZERO or abs(b - a) <= tol:
            return b
        if (fb > ZERO and fc > ZERO) or (fb < ZERO and fc < ZERO):
            c, fc = a, fa
            d = e = b - a

        if abs(fc) < abs(fb):
            a, b, c = b, c, b
            fa, fb, fc = fb, fc, fb

        tol1 = Decimal("2") * Decimal("1e-24") * abs(b) + tol / TWO
        m = (c - b) / TWO
        if abs(m) <= tol1 or fb == ZERO:
            return b

        if abs(e) >= tol1 and abs(fa) > abs(fb):
            s = fb / fa
            if a == c:
                p = TWO * m * s
                q = ONE - s
            else:
                q = fa / fc
                r = fb / fc
                p = s * (TWO * m * q * (q - r) - (b - a) * (r - ONE))
                q = (q - ONE) * (r - ONE) * (s - ONE)
            if p > ZERO:
                q = -q
            p = abs(p)
            min1 = Decimal("3") * m * q - abs(tol1 * q)
            min2 = abs(e * q)
            if TWO * p < min(min1, min2):
                e = d
                d = p / q
            else:
                d = m
                e = m
        else:
            d = m
            e = m

        a, fa = b, fb
        b = b + d if abs(d) > tol1 else b + (tol1 if m > ZERO else -tol1)
        fb = fn(b)

    return b


def solve_yield_from_price(
    future_cfs: Sequence[CashFlow],
    exponents: Sequence[Decimal],
    freq_eff: int,
    target_dirty_price: Decimal,
    initial_guess: Decimal = Decimal("0.05"),
) -> Decimal:
    """
    Solve YTM via safeguarded Newton-Raphson with guaranteed Brent bracketed fallback.
    """
    if not future_cfs:
        return ZERO
    if target_dirty_price <= ZERO:
        raise ValueError(f"target_dirty_price must be positive, got {target_dirty_price}")

    min_yield = -Decimal(freq_eff) * Decimal("0.90")
    max_yield = Decimal("10.0")

    def _residual(y: Decimal) -> Decimal:
        p, _, _, _ = price_analytics_from_yield(future_cfs, exponents, freq_eff, y)
        return p - target_dirty_price

    # Fast Newton-Raphson phase guarded inside [min_yield, max_yield]
    y = max(min_yield + Decimal("0.01"), min(max_yield - Decimal("0.01"), initial_guess))
    for _ in range(25):
        p, dp_dy, _, _ = price_analytics_from_yield(future_cfs, exponents, freq_eff, y)
        diff = p - target_dirty_price
        if abs(diff) <= SOLVER_TOL:
            return y
        if dp_dy == ZERO or abs(dp_dy) < Decimal("1e-18"):
            break
        y_next = y - FINANCIAL_CONTEXT.divide(diff, dp_dy)
        if y_next <= min_yield or y_next >= max_yield:
            break
        if abs(y_next - y) <= SOLVER_TOL:
            return y_next
        y = y_next

    # Guaranteed Brent fallback
    lo = min_yield
    hi = max_yield
    if _residual(lo) * _residual(hi) > ZERO:
        hi = Decimal("50.0")
    return _brent_solve(_residual, lo, hi, tol=SOLVER_TOL)


def price_from_curve(
    bond: BondSpec,
    schedule: Sequence[CashFlow],
    settlement_date: date,
    market: MarketSnapshot,
    z_spread: Decimal = ZERO,
) -> Decimal:
    """Compute dirty price by discounting future cash flows on curve + spread + z_spread."""
    dirty = ZERO
    df_settle = market.total_discount_factor(settlement_date, bond.credit_sector, z_spread)
    for cf in schedule:
        if cf.payment_date > settlement_date:
            df_pay = market.total_discount_factor(cf.payment_date, bond.credit_sector, z_spread)
            # Forward discount factor from settlement_date to payment_date
            rel_df = FINANCIAL_CONTEXT.divide(df_pay, df_settle)
            dirty = FINANCIAL_CONTEXT.add(dirty, FINANCIAL_CONTEXT.multiply(cf.total_amount, rel_df))
    return dirty


def solve_z_spread(
    bond: BondSpec,
    schedule: Sequence[CashFlow],
    settlement_date: date,
    market: MarketSnapshot,
    target_dirty_price: Decimal,
) -> Decimal:
    """Solve deterministic constant Z-spread over benchmark + sector curve with adaptive bracketing."""
    def _res(z: Decimal) -> Decimal:
        return price_from_curve(bond, schedule, settlement_date, market, z_spread=z) - target_dirty_price

    lo = Decimal("-0.25")
    hi = Decimal("1.50")
    f_lo = _res(lo)
    f_hi = _res(hi)

    # Dynamically widen bracket for extreme spreads or distressed/deep-premium quotes
    for _ in range(12):
        if f_lo * f_hi <= ZERO:
            break
        if f_lo < ZERO:
            lo = lo * Decimal("2") - Decimal("0.25")
            f_lo = _res(lo)
        if f_hi > ZERO:
            hi = hi * Decimal("2") + Decimal("0.50")
            f_hi = _res(hi)

    return _brent_solve(_res, lo, hi, tol=SOLVER_TOL)


def compute_yield_to_worst(
    bond: BondSpec,
    schedule: Sequence[CashFlow],
    settlement_date: date,
    target_dirty_price: Decimal,
    ytm: Decimal,
) -> Tuple[Decimal, date]:
    """Evaluate Yield-to-Worst across maturity and eligible future call dates."""
    worst_yield = ytm
    worst_date = bond.maturity_date

    if not bond.option_schedule:
        return worst_yield, worst_date

    for opt in sorted(bond.option_schedule, key=lambda o: o.exercise_date):
        if opt.option_type != OptionType.CALL or opt.exercise_date <= settlement_date:
            continue

        # Truncate cash flows at exercise date; replace remaining principal with call strike
        call_cfs: List[CashFlow] = []
        for cf in schedule:
            if cf.payment_date <= settlement_date:
                continue
            if cf.payment_date < opt.exercise_date:
                call_cfs.append(cf)
            elif cf.payment_date == opt.exercise_date:
                total = FINANCIAL_CONTEXT.add(cf.coupon_amount, opt.strike_price)
                call_cfs.append(
                    CashFlow(
                        period_index=cf.period_index,
                        accrual_start=cf.accrual_start,
                        accrual_end=cf.accrual_end,
                        payment_date=cf.payment_date,
                        ref_start=cf.ref_start,
                        ref_end=cf.ref_end,
                        notional_start=cf.notional_start,
                        coupon_rate=cf.coupon_rate,
                        year_fraction=cf.year_fraction,
                        coupon_amount=cf.coupon_amount,
                        principal_amount=opt.strike_price,
                        total_amount=total,
                        is_stub=cf.is_stub,
                    )
                )
                break
            else:
                # Call exercise inside coupon period: pro-rata accrued coupon + strike
                is_front = bond.stub_convention in (StubConvention.SHORT_FRONT, StubConvention.LONG_FRONT)
                stub_dcf = year_fraction(
                    cf.accrual_start,
                    opt.exercise_date,
                    bond.day_count,
                    frequency=bond.frequency,
                    ref_start=cf.ref_start,
                    ref_end=cf.ref_end,
                    eom_rule=bond.eom_rule,
                    is_front_stub=is_front,
                )
                stub_cpn = FINANCIAL_CONTEXT.multiply(
                    FINANCIAL_CONTEXT.multiply(cf.notional_start, cf.coupon_rate),
                    stub_dcf,
                )
                total = FINANCIAL_CONTEXT.add(stub_cpn, opt.strike_price)
                call_cfs.append(
                    CashFlow(
                        period_index=cf.period_index,
                        accrual_start=cf.accrual_start,
                        accrual_end=opt.exercise_date,
                        payment_date=opt.exercise_date,
                        ref_start=cf.ref_start,
                        ref_end=cf.ref_end,
                        notional_start=cf.notional_start,
                        coupon_rate=cf.coupon_rate,
                        year_fraction=stub_dcf,
                        coupon_amount=stub_cpn,
                        principal_amount=opt.strike_price,
                        total_amount=total,
                        is_stub=True,
                    )
                )
                break

        if not call_cfs:
            continue
        exps, freq_eff = _cashflow_exponents(call_cfs, settlement_date, bond)
        ytc = solve_yield_from_price(call_cfs, exps, freq_eff, target_dirty_price, initial_guess=ytm)
        if ytc < worst_yield:
            worst_yield = ytc
            worst_date = opt.exercise_date

    return worst_yield, worst_date


def price_bond(
    bond: BondSpec,
    market: MarketSnapshot,
    *,
    settlement_date: date | None = None,
    flat_yield: Decimal | None = None,
    market_clean_price: Decimal | None = None,
    z_spread: Decimal = ZERO,
    include_ytw: bool = True,
) -> PricingResult:
    """
    Price a single bond deterministically and compute full risk analytics.
    - If `flat_yield` is supplied, prices directly from that YTM.
    - Else if `market_clean_price` is supplied, solves YTM + Z-spread from market quote.
    - Else discounts cash flows off `market` curve (+ `z_spread`) and solves implied YTM.
    """
    settle = settlement_date or compute_settlement_date(bond, market.valuation_date, market)
    if settle >= bond.maturity_date:
        raise ValueError(f"Settlement date ({settle}) must precede maturity_date ({bond.maturity_date})")

    fwd_fn = market.build_forward_rate_fn(bond.day_count) if bond.bond_type == BondType.FLOATING else None
    schedule = generate_cashflow_schedule(
        bond,
        calendar=market.calendar,
        forward_rate_fn=fwd_fn,
        valuation_date=market.valuation_date,
    )
    future_cfs = _future_cashflows(schedule, settle)
    exps, freq_eff = _cashflow_exponents(future_cfs, settle, bond)
    accrued = compute_accrued_interest(bond, schedule, settle)

    solved_z_spread: Decimal | None = None
    if flat_yield is not None:
        ytm = to_decimal(flat_yield)
        dirty, _, mac_dur, convexity = price_analytics_from_yield(future_cfs, exps, freq_eff, ytm)
        clean = FINANCIAL_CONTEXT.subtract(dirty, accrued)
    elif market_clean_price is not None:
        clean = to_decimal(market_clean_price)
        dirty = FINANCIAL_CONTEXT.add(clean, accrued)
        ytm = solve_yield_from_price(future_cfs, exps, freq_eff, dirty)
        _, _, mac_dur, convexity = price_analytics_from_yield(future_cfs, exps, freq_eff, ytm)
        solved_z_spread = solve_z_spread(bond, schedule, settle, market, dirty)
    else:
        dirty = price_from_curve(bond, schedule, settle, market, z_spread=z_spread)
        clean = FINANCIAL_CONTEXT.subtract(dirty, accrued)
        ytm = solve_yield_from_price(future_cfs, exps, freq_eff, dirty)
        _, _, mac_dur, convexity = price_analytics_from_yield(future_cfs, exps, freq_eff, ytm)
        solved_z_spread = to_decimal(z_spread)

    one_plus_y_f = FINANCIAL_CONTEXT.add(ONE, FINANCIAL_CONTEXT.divide(ytm, Decimal(freq_eff)))
    mod_dur = FINANCIAL_CONTEXT.divide(mac_dur, one_plus_y_f)

    # Central finite-difference DV01 (price drop per 1 bp parallel yield shift)
    p_up, _, _, _ = price_analytics_from_yield(future_cfs, exps, freq_eff, ytm + BASIS_POINT)
    p_dn, _, _, _ = price_analytics_from_yield(future_cfs, exps, freq_eff, ytm - BASIS_POINT)
    dv01 = FINANCIAL_CONTEXT.divide(FINANCIAL_CONTEXT.subtract(p_dn, p_up), TWO)

    ytw: Decimal | None = None
    worst_date: date | None = None
    if include_ytw and bond.option_schedule:
        ytw_raw, worst_date = compute_yield_to_worst(bond, schedule, settle, dirty, ytm)
        ytw = q_rate(ytw_raw)

    return PricingResult(
        bond_id=bond.bond_id,
        valuation_date=market.valuation_date,
        settlement_date=settle,
        dirty_price=q_price(dirty),
        clean_price=q_price(clean),
        accrued_interest=q_price(accrued),
        ytm=q_rate(ytm),
        macaulay_duration=q_rate(mac_dur),
        modified_duration=q_rate(mod_dur),
        dv01=q_price(dv01),
        convexity=q_rate(convexity),
        z_spread=q_rate(solved_z_spread) if solved_z_spread is not None else None,
        yield_to_worst=ytw,
        worst_workout_date=worst_date,
        cashflow_count=len(schedule),
    )
