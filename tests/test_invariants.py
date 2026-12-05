import random
import unittest
from datetime import date, datetime, timedelta
from decimal import Decimal

from bond_engine.benchmark import build_synthetic_market, generate_synthetic_portfolio
from bond_engine.elasticity import ConstantElasticityDemand, LogisticDemandCurve
from bond_engine.engine import BatchJob, BatchPricingEngine
from bond_engine.pricing import price_bond
from bond_engine.schedule import generate_cashflow_schedule
from bond_engine.types import (
    AmortizationStep,
    BondSpec,
    BondType,
    DayCountConvention,
    StubConvention,
)


class TestSystemInvariantsAndAdversarialCases(unittest.TestCase):
    def setUp(self) -> None:
        self.market = build_synthetic_market(date(2026, 12, 4))

    def test_invariant_strict_price_yield_monotonicity_and_positive_convexity(self) -> None:
        jobs = generate_synthetic_portfolio(count=40, seed=101, val_date=self.market.valuation_date)
        for job in jobs:
            bond = job.bond
            r_low = price_bond(bond, self.market, flat_yield=Decimal("0.04"), include_ytw=False)
            r_mid = price_bond(bond, self.market, flat_yield=Decimal("0.08"), include_ytw=False)
            r_hi = price_bond(bond, self.market, flat_yield=Decimal("0.14"), include_ytw=False)

            self.assertGreater(r_low.dirty_price, r_mid.dirty_price)
            self.assertGreater(r_mid.dirty_price, r_hi.dirty_price)
            self.assertGreater(r_low.convexity, Decimal("0"))
            self.assertGreater(r_mid.convexity, Decimal("0"))
            self.assertGreater(r_hi.convexity, Decimal("0"))

    def test_invariant_dirty_equals_clean_plus_accrued_under_fuzzing(self) -> None:
        jobs = generate_synthetic_portfolio(count=60, seed=777, val_date=self.market.valuation_date)
        out = BatchPricingEngine(workers=1).price_batch(jobs, self.market)
        for res in out.results:
            self.assertEqual(res.dirty_price - res.clean_price, res.accrued_interest)
            if jobs[0].bond.bond_type == BondType.ZERO_COUPON:
                self.assertGreater(res.dirty_price, Decimal("0"))

    def test_invariant_cross_worker_and_permutation_determinism(self) -> None:
        jobs = generate_synthetic_portfolio(count=80, seed=2026, val_date=self.market.valuation_date)
        out_seq = BatchPricingEngine(workers=1).price_batch(jobs, self.market)
        out_par = BatchPricingEngine(workers=4, execution_mode="process").price_batch(jobs, self.market)
        self.assertEqual(out_seq.metrics.result_digest_sha256, out_par.metrics.result_digest_sha256)

        # Permuted order must produce exact identical per-bond results when keyed by bond_id
        shuffled = list(jobs)
        random.Random(99).shuffle(shuffled)
        out_shuf = BatchPricingEngine(workers=2, execution_mode="thread").price_batch(shuffled, self.market)

        map_seq = {r.bond_id: r for r in out_seq.results}
        map_shuf = {r.bond_id: r for r in out_shuf.results}
        self.assertEqual(map_seq, map_shuf)

    def test_invariant_law_of_demand_across_models(self) -> None:
        models = [
            ConstantElasticityDemand(Decimal("100"), Decimal("500"), Decimal("-1.8")),
            LogisticDemandCurve(Decimal("1000"), Decimal("100"), Decimal("0.35")),
        ]
        prices = [Decimal(p) for p in range(70, 131, 5)]
        for model in models:
            qs = [model.quantity_at_price(p) for p in prices]
            for i in range(len(qs) - 1):
                self.assertGreaterEqual(qs[i], qs[i + 1])
                self.assertLessEqual(model.point_elasticity(prices[i]), Decimal("0"))

    def test_adversarial_extreme_yields_and_leap_boundaries(self) -> None:
        # Distressed 150% yield & negative -2% yield convergence
        bond = BondSpec(
            bond_id="EXTREME",
            issue_date=date(2024, 2, 29),
            maturity_date=date(2032, 2, 29),
            coupon_rate=Decimal("0.075"),
            frequency=2,
            day_count=DayCountConvention.ACT_ACT_ISDA,
            stub_convention=StubConvention.SHORT_FRONT,
            eom_rule=True,
        )
        for y in [Decimal("-0.02"), Decimal("1.50")]:
            r = price_bond(bond, self.market, flat_yield=y)
            rt = price_bond(bond, self.market, market_clean_price=r.clean_price)
            self.assertAlmostEqual(float(rt.ytm), float(y), places=7)

    def test_adversarial_stale_market_and_invalid_specs_rejected(self) -> None:
        with self.assertRaises(ValueError):
            BatchPricingEngine(workers=1).price_batch(
                [],
                self.market,
                reference_time=self.market.as_of_timestamp + timedelta(days=5),
            )
        with self.assertRaises(ValueError):
            BondSpec(
                bond_id="BAD_DATES",
                issue_date=date(2030, 1, 1),
                maturity_date=date(2028, 1, 1),
            )
        with self.assertRaises(ValueError):
            BondSpec(
                bond_id="BAD_AMORT",
                issue_date=date(2026, 1, 1),
                maturity_date=date(2028, 1, 1),
                face_value=Decimal("100"),
                amortization_schedule=(AmortizationStep(date(2027, 1, 1), Decimal("120")),),
            )


if __name__ == "__main__":
    unittest.main()
