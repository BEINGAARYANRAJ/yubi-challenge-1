"""CLI entrypoint for batch evaluation, custom JSON/stdin input, and interactive pricing."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List

from bond_engine.benchmark import run_benchmark
from bond_engine.calendar import HolidayCalendar
from bond_engine.elasticity import (
    ConstantElasticityDemand,
    LogisticDemandCurve,
    OrderBookDemand,
    OrderTranche,
    solve_market_clearing,
)
from bond_engine.engine import BatchJob, BatchPricingEngine
from bond_engine.market_data import CurveInterpolation, CurvePoint, MarketSnapshot, SpreadCurve, YieldCurve
from bond_engine.server import evaluate_api_payload
from bond_engine.types import (
    AmortizationStep,
    BondSpec,
    BondType,
    BusinessDayConvention,
    CouponStep,
    DayCountConvention,
    OptionScheduleItem,
    OptionType,
    StubConvention,
)


def _parse_date(val: str) -> date:
    return date.fromisoformat(val)


def load_market_snapshot(path: Path) -> MarketSnapshot:
    raw = json.loads(path.read_text(encoding="utf-8"))
    bench_raw = raw["benchmark_curve"]
    bench = YieldCurve(
        curve_id=bench_raw["curve_id"],
        interpolation=CurveInterpolation(bench_raw.get("interpolation", "LOG_LINEAR_DF")),
        day_count=DayCountConvention(bench_raw.get("day_count", "ACT/365F")),
        points=tuple(CurvePoint(p["tenor_years"], p["zero_rate"]) for p in bench_raw["points"]),
    )
    spreads: Dict[str, SpreadCurve] = {}
    for sector, pts in raw.get("spread_curves", {}).items():
        spreads[sector] = SpreadCurve(
            sector=sector,
            points=tuple(CurvePoint(p["tenor_years"], p["zero_rate"]) for p in pts),
        )
    holidays = [_parse_date(d) for d in raw.get("holidays", [])]
    cal = HolidayCalendar.from_dates(raw.get("calendar_name", "MUMBAI_FI"), holidays)
    return MarketSnapshot(
        valuation_date=_parse_date(raw["valuation_date"]),
        as_of_timestamp=datetime.fromisoformat(raw["as_of_timestamp"]),
        benchmark_curve=bench,
        spread_curves=spreads,
        calendar=cal,
        max_staleness_seconds=int(raw.get("max_staleness_seconds", 86400)),
    )


def load_portfolio(path: Path) -> List[BatchJob]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    jobs: List[BatchJob] = []
    for item in raw["bonds"]:
        steps = tuple(
            CouponStep(_parse_date(s["effective_date"]), Decimal(str(s["annual_rate"])))
            for s in item.get("coupon_steps", [])
        )
        amorts = tuple(
            AmortizationStep(_parse_date(a["payment_date"]), Decimal(str(a["principal_amount"])))
            for a in item.get("amortization_schedule", [])
        )
        opts = tuple(
            OptionScheduleItem(
                _parse_date(o["exercise_date"]),
                Decimal(str(o["strike_price"])),
                OptionType(o.get("option_type", "CALL")),
            )
            for o in item.get("option_schedule", [])
        )
        spec = BondSpec(
            bond_id=item["bond_id"],
            issue_date=_parse_date(item["issue_date"]),
            maturity_date=_parse_date(item["maturity_date"]),
            face_value=Decimal(str(item.get("face_value", "100"))),
            coupon_rate=Decimal(str(item.get("coupon_rate", "0"))),
            frequency=int(item.get("frequency", 2)),
            bond_type=BondType(item.get("bond_type", "FIXED")),
            day_count=DayCountConvention(item.get("day_count", "ACT/ACT_ICMA")),
            business_day_convention=BusinessDayConvention(
                item.get("business_day_convention", "MODIFIED_FOLLOWING")
            ),
            stub_convention=StubConvention(item.get("stub_convention", "SHORT_FRONT")),
            eom_rule=bool(item.get("eom_rule", True)),
            accrual_adjusted=bool(item.get("accrual_adjusted", False)),
            settlement_days=int(item.get("settlement_days", 2)),
            ex_dividend_days=int(item.get("ex_dividend_days", 0)),
            spread=Decimal(str(item.get("spread", "0"))),
            floor_rate=Decimal(str(item["floor_rate"])) if item.get("floor_rate") is not None else None,
            cap_rate=Decimal(str(item["cap_rate"])) if item.get("cap_rate") is not None else None,
            fixing_rate=Decimal(str(item["fixing_rate"])) if item.get("fixing_rate") is not None else None,
            coupon_steps=steps,
            amortization_schedule=amorts,
            option_schedule=opts,
            credit_sector=item.get("credit_sector", "IG_CORP"),
        )
        jobs.append(
            BatchJob(
                bond=spec,
                flat_yield=Decimal(str(item["flat_yield"])) if item.get("flat_yield") is not None else None,
                market_clean_price=(
                    Decimal(str(item["market_clean_price"]))
                    if item.get("market_clean_price") is not None
                    else None
                ),
                z_spread=Decimal(str(item.get("z_spread", "0"))),
            )
        )
    return jobs


def load_elasticity_scenarios(
    path: Path,
    jobs: List[BatchJob],
    market: MarketSnapshot,
) -> Dict[str, Any]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    target_id = raw.get("target_bond_id")
    anchor_bond = next((j.bond for j in jobs if j.bond.bond_id == target_id), jobs[0].bond)

    results = {}
    for sc in raw["scenarios"]:
        mtype = sc["model_type"]
        if mtype == "ISOELASTIC":
            demand = ConstantElasticityDemand(
                Decimal(str(sc["reference_price"])),
                Decimal(str(sc["reference_quantity"])),
                Decimal(str(sc["elasticity"])),
            )
        elif mtype == "LOGISTIC":
            demand = LogisticDemandCurve(
                Decimal(str(sc["max_quantity"])),
                Decimal(str(sc["midpoint_price"])),
                Decimal(str(sc["steepness"])),
            )
        elif mtype == "ORDER_BOOK":
            demand = OrderBookDemand(
                tuple(
                    OrderTranche(
                        t["bidder_id"],
                        Decimal(str(t["limit_price"])),
                        Decimal(str(t["quantity"])),
                    )
                    for t in sc["tranches"]
                ),
                price_band=Decimal(str(sc.get("price_band", "0.25"))),
            )
        else:
            raise ValueError(f"Unsupported demand model_type: {mtype}")

        results[sc["name"]] = solve_market_clearing(
            demand,
            target_supply=Decimal(str(sc["target_supply"])),
            bond=anchor_bond,
            market=market,
        )
    return results


def run_end_to_end(
    market_path: Path,
    portfolio_path: Path,
    elasticity_path: Path,
    bench_count: int,
    workers: int,
) -> Dict[str, Any]:
    market = load_market_snapshot(market_path)
    jobs = load_portfolio(portfolio_path)

    engine = BatchPricingEngine(workers=1)
    batch_out = engine.price_batch(jobs, market)
    elasticity_scenarios = load_elasticity_scenarios(elasticity_path, jobs, market)
    bench_report = run_benchmark(count=bench_count, workers=workers)

    return {
        "valuation_date": market.valuation_date.isoformat(),
        "portfolio_results": [
            {
                "bond_id": r.bond_id,
                "settlement_date": r.settlement_date.isoformat(),
                "clean_price": format(r.clean_price, "f"),
                "dirty_price": format(r.dirty_price, "f"),
                "accrued_interest": format(r.accrued_interest, "f"),
                "ytm_pct": format((r.ytm * Decimal("100")).quantize(Decimal("0.0001")), "f"),
                "mod_duration": format(r.modified_duration.quantize(Decimal("0.0001")), "f"),
                "dv01": format(r.dv01.quantize(Decimal("0.0001")), "f"),
                "convexity": format(r.convexity.quantize(Decimal("0.0001")), "f"),
                "z_spread_bps": (
                    format((r.z_spread * Decimal("10000")).quantize(Decimal("0.01")), "f")
                    if r.z_spread is not None
                    else None
                ),
                "ytw_pct": (
                    format((r.yield_to_worst * Decimal("100")).quantize(Decimal("0.0001")), "f")
                    if r.yield_to_worst is not None
                    else None
                ),
                "cashflow_count": r.cashflow_count,
            }
            for r in batch_out.results
        ],
        "portfolio_digest_sha256": batch_out.metrics.result_digest_sha256,
        "elasticity_clearing": {
            name: {
                "bond_id": res.bond_id,
                "target_supply": format(res.target_supply, "f"),
                "clearing_clean_price": format(res.clearing_clean_price, "f"),
                "clearing_ytm_pct": format((res.clearing_ytm * Decimal("100")).quantize(Decimal("0.0001")), "f"),
                "point_price_elasticity": format(res.point_price_elasticity.quantize(Decimal("0.0001")), "f"),
                "yield_elasticity": format(res.yield_elasticity.quantize(Decimal("0.0001")), "f"),
                "issuance_proceeds": format(res.issuance_proceeds, "f"),
                "supply_shock_10pct_price_impact": format(res.supply_shock_10pct_price_impact, "f"),
            }
            for name, res in elasticity_scenarios.items()
        },
        "benchmark": bench_report,
    }


def _prompt(label: str, default: str) -> str:
    raw = input(f"{label} [{default}]: ").strip()
    return raw if raw else default


def run_interactive() -> Dict[str, Any]:
    """Prompt the user for custom bond, market, and elasticity parameters."""
    print("=== Interactive Bond Pricing & Elasticity Entry ===")
    val_date = _prompt("Valuation Date (YYYY-MM-DD)", "2026-12-04")
    bond_id = _prompt("Bond ID", "USER_CUSTOM_BOND")
    bond_type = _prompt("Bond Type (FIXED|ZERO_COUPON|FLOATING|STEP_UP|AMORTIZING)", "FIXED")
    issue_date = _prompt("Issue Date (YYYY-MM-DD)", "2026-01-15")
    maturity_date = _prompt("Maturity Date (YYYY-MM-DD)", "2031-01-15")
    face_value = _prompt("Face Value", "100")
    coupon_rate = _prompt("Coupon Rate (decimal, e.g. 0.085 for 8.5%)", "0.085")
    frequency = _prompt("Coupon Frequency (0, 1, 2, 4, 12)", "2")
    day_count = _prompt("Day Count (ACT/ACT_ICMA|ACT/ACT_ISDA|30/360_US|30E/360|ACT/365F|ACT/360)", "ACT/ACT_ICMA")
    stub = _prompt("Stub Convention (SHORT_FRONT|LONG_FRONT|SHORT_BACK|LONG_BACK)", "SHORT_FRONT")
    zero_5y = _prompt("Benchmark 5Y Zero Rate (decimal)", "0.070")
    credit_spread = _prompt("Credit Spread (decimal)", "0.012")
    flat_yield = _prompt("Flat Yield override (blank to use curve)", "")
    elasticity = _prompt("Price Elasticity of Demand (negative, e.g. -2.5)", "-2.5")
    target_supply = _prompt("Target Issuance Supply", "525")

    payload: Dict[str, Any] = {
        "valuation_date": val_date,
        "curve_points": [
            {"tenor_years": "1.0", "zero_rate": zero_5y},
            {"tenor_years": "10.0", "zero_rate": zero_5y},
        ],
        "credit_spread": credit_spread,
        "bond": {
            "bond_id": bond_id,
            "bond_type": bond_type,
            "issue_date": issue_date,
            "maturity_date": maturity_date,
            "face_value": face_value,
            "coupon_rate": coupon_rate,
            "frequency": int(frequency),
            "day_count": day_count,
            "stub_convention": stub,
        },
        "flat_yield": flat_yield or None,
        "demand": {
            "model_type": "ISOELASTIC",
            "target_supply": target_supply,
            "reference_price": "100",
            "reference_quantity": "500",
            "elasticity": elasticity,
        },
    }
    return evaluate_api_payload(payload)


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Yubi High-Precision Bond Pricing Engine CLI")
    parser.add_argument("--market", type=Path, default=Path("sample_data/market_data.json"))
    parser.add_argument("--portfolio", type=Path, default=Path("sample_data/bonds_portfolio.json"))
    parser.add_argument("--elasticity", type=Path, default=Path("sample_data/elasticity.json"))
    parser.add_argument("--bench-count", type=int, default=500)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--interactive", action="store_true", help="Enter custom bond & elasticity inputs")
    parser.add_argument("--stdin-json", action="store_true", help="Read single custom JSON payload from stdin")
    args = parser.parse_args(argv)

    if args.interactive:
        output = run_interactive()
    elif args.stdin_json:
        payload = json.loads(sys.stdin.read())
        output = evaluate_api_payload(payload)
    else:
        output = run_end_to_end(
            args.market,
            args.portfolio,
            args.elasticity,
            args.bench_count,
            args.workers,
        )
    print(json.dumps(output, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
