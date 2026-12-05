"""Reproducible throughput, latency percentile, and cross-worker determinism benchmark."""

from __future__ import annotations

import random
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Dict, List

from bond_engine.calendar import HolidayCalendar
from bond_engine.daycount import last_day_of_month
from bond_engine.engine import BatchJob, BatchPricingEngine
from bond_engine.market_data import CurveInterpolation, CurvePoint, MarketSnapshot, SpreadCurve, YieldCurve
from bond_engine.types import (
    BondSpec,
    BondType,
    BusinessDayConvention,
    DayCountConvention,
    OptionScheduleItem,
    OptionType,
    StubConvention,
)


def build_synthetic_market(valuation_date: date = date(2026, 12, 4)) -> MarketSnapshot:
    bench = YieldCurve(
        curve_id="INR_GSEC_BENCH",
        interpolation=CurveInterpolation.LOG_LINEAR_DF,
        points=(
            CurvePoint("0.25", "0.0640"),
            CurvePoint("0.5", "0.0650"),
            CurvePoint("1.0", "0.0662"),
            CurvePoint("2.0", "0.0675"),
            CurvePoint("3.0", "0.0685"),
            CurvePoint("5.0", "0.0702"),
            CurvePoint("7.0", "0.0715"),
            CurvePoint("10.0", "0.0725"),
            CurvePoint("15.0", "0.0734"),
            CurvePoint("30.0", "0.0742"),
        ),
    )
    spreads = {
        "SOVEREIGN": SpreadCurve("SOVEREIGN", (CurvePoint("1.0", "0.0"), CurvePoint("10.0", "0.0"))),
        "AAA_PSU": SpreadCurve("AAA_PSU", (CurvePoint("1.0", "0.0045"), CurvePoint("10.0", "0.0065"))),
        "IG_CORP": SpreadCurve("IG_CORP", (CurvePoint("1.0", "0.0110"), CurvePoint("10.0", "0.0155"))),
        "HY_CORP": SpreadCurve("HY_CORP", (CurvePoint("1.0", "0.0320"), CurvePoint("10.0", "0.0410"))),
    }
    cal = HolidayCalendar.from_dates(
        "MUMBAI_FI",
        [date(2026, 12, 25), date(2027, 1, 26), date(2027, 5, 1), date(2027, 8, 15), date(2027, 10, 2)],
    )
    return MarketSnapshot(
        valuation_date=valuation_date,
        as_of_timestamp=datetime(2026, 12, 4, 16, 30, 0),
        benchmark_curve=bench,
        spread_curves=spreads,
        calendar=cal,
    )


def generate_synthetic_portfolio(count: int, seed: int = 42, val_date: date = date(2026, 12, 4)) -> List[BatchJob]:
    """Generate `count` deterministic out-of-sample diverse bond jobs."""
    rng = random.Random(seed)
    day_counts = list(DayCountConvention)
    stubs = list(StubConvention)
    bdcs = [
        BusinessDayConvention.MODIFIED_FOLLOWING,
        BusinessDayConvention.FOLLOWING,
        BusinessDayConvention.PRECEDING,
    ]
    sectors = ["SOVEREIGN", "AAA_PSU", "IG_CORP", "HY_CORP"]
    freqs = [1, 2, 4]

    jobs: List[BatchJob] = []
    for i in range(count):
        tenor_years = rng.choice([2, 3, 5, 7, 10, 12, 15])
        issue_offset_days = rng.randint(45, 720)
        issue = val_date - timedelta(days=issue_offset_days)
        mat_year = val_date.year + tenor_years
        mat_month = rng.randint(1, 12)
        mat_day = min(rng.choice([15, 28, 30]), last_day_of_month(mat_year, mat_month))
        maturity = date(mat_year, mat_month, mat_day)
        kind_roll = rng.random()

        if kind_roll < 0.15:
            spec = BondSpec(
                bond_id=f"SYNTH_ZCB_{i:05d}",
                issue_date=issue,
                maturity_date=maturity,
                face_value=Decimal("100"),
                coupon_rate=Decimal("0"),
                frequency=0,
                bond_type=BondType.ZERO_COUPON,
                day_count=rng.choice([DayCountConvention.ACT_365F, DayCountConvention.ACT_ACT_ISDA]),
                business_day_convention=rng.choice(bdcs),
                credit_sector=rng.choice(sectors),
            )
        elif kind_roll < 0.30:
            spec = BondSpec(
                bond_id=f"SYNTH_FRN_{i:05d}",
                issue_date=issue,
                maturity_date=maturity,
                face_value=Decimal("100"),
                coupon_rate=Decimal("0.065"),
                frequency=4,
                bond_type=BondType.FLOATING,
                day_count=DayCountConvention.ACT_360,
                business_day_convention=BusinessDayConvention.MODIFIED_FOLLOWING,
                spread=Decimal(f"0.0{rng.randint(10, 28)}"),
                floor_rate=Decimal("0.050"),
                cap_rate=Decimal("0.115"),
                fixing_rate=Decimal("0.066"),
                credit_sector=rng.choice(sectors),
            )
        else:
            cpn = Decimal(f"0.0{rng.randint(58, 99)}")
            opt_sched = ()
            if rng.random() < 0.25 and tenor_years >= 5:
                call_date = date(val_date.year + 2, maturity.month, min(28, maturity.day))
                opt_sched = (OptionScheduleItem(call_date, Decimal("101.50"), OptionType.CALL),)
            spec = BondSpec(
                bond_id=f"SYNTH_FIX_{i:05d}",
                issue_date=issue,
                maturity_date=maturity,
                face_value=Decimal("100"),
                coupon_rate=cpn,
                frequency=rng.choice(freqs),
                bond_type=BondType.FIXED,
                day_count=rng.choice(day_counts),
                business_day_convention=rng.choice(bdcs),
                stub_convention=rng.choice(stubs),
                eom_rule=rng.choice([True, False]),
                option_schedule=opt_sched,
                credit_sector=rng.choice(sectors),
            )
        jobs.append(BatchJob(bond=spec))
    return jobs


def run_benchmark(count: int = 500, workers: int = 4) -> Dict[str, object]:
    market = build_synthetic_market()
    jobs = generate_synthetic_portfolio(count=count, val_date=market.valuation_date)

    seq_engine = BatchPricingEngine(workers=1)
    seq_out = seq_engine.price_batch(jobs, market)

    par_engine = BatchPricingEngine(workers=workers, execution_mode="process")
    par_out = par_engine.price_batch(jobs, market)

    parity_ok = seq_out.metrics.result_digest_sha256 == par_out.metrics.result_digest_sha256

    return {
        "portfolio_size": count,
        "sequential": {
            "elapsed_ms": seq_out.metrics.total_elapsed_ms,
            "throughput_bonds_per_sec": seq_out.metrics.throughput_bonds_per_sec,
            "p50_us": seq_out.metrics.p50_latency_us,
            "p95_us": seq_out.metrics.p95_latency_us,
            "p99_us": seq_out.metrics.p99_latency_us,
            "sha256": seq_out.metrics.result_digest_sha256,
        },
        "parallel": {
            "workers": workers,
            "elapsed_ms": par_out.metrics.total_elapsed_ms,
            "throughput_bonds_per_sec": par_out.metrics.throughput_bonds_per_sec,
            "p50_us": par_out.metrics.p50_latency_us,
            "p95_us": par_out.metrics.p95_latency_us,
            "p99_us": par_out.metrics.p99_latency_us,
            "sha256": par_out.metrics.result_digest_sha256,
        },
        "deterministic_parity_verified": parity_ok,
    }
