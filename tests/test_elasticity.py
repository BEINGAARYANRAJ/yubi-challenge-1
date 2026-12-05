import unittest
from datetime import date
from decimal import Decimal

from bond_engine.benchmark import build_synthetic_market
from bond_engine.elasticity import (
    ConstantElasticityDemand,
    LogisticDemandCurve,
    OrderBookDemand,
    OrderTranche,
    arc_price_elasticity,
    solve_market_clearing,
)
from bond_engine.types import BondSpec, DayCountConvention


class TestPriceElasticityOfDemand(unittest.TestCase):
    def setUp(self) -> None:
        self.market = build_synthetic_market(date(2026, 12, 4))
        self.bond = BondSpec(
            bond_id="ELAST_BOND",
            issue_date=date(2026, 6, 1),
            maturity_date=date(2031, 6, 1),
            coupon_rate=Decimal("0.08"),
            frequency=2,
            day_count=DayCountConvention.ACT_ACT_ICMA,
        )

    def test_isoelastic_curve_and_clearing(self) -> None:
        demand = ConstantElasticityDemand(
            reference_price=Decimal("100"),
            reference_quantity=Decimal("500"),
            elasticity=Decimal("-2.5"),
        )
        self.assertEqual(demand.point_elasticity(Decimal("98")), Decimal("-2.5"))
        clearing = solve_market_clearing(demand, Decimal("550"), self.bond, self.market)
        q_check = demand.quantity_at_price(clearing.clearing_clean_price)
        self.assertAlmostEqual(float(q_check), 550.0, places=4)
        # Supply expansion pushes clearing price down
        self.assertLess(clearing.supply_shock_10pct_price_impact, Decimal("0"))
        # Yield elasticity is positive (higher yield -> lower price -> higher demand)
        self.assertGreater(clearing.yield_elasticity, Decimal("0"))

    def test_logistic_analytical_elasticity_matches_finite_difference(self) -> None:
        demand = LogisticDemandCurve(
            max_quantity=Decimal("1000"),
            midpoint_price=Decimal("100"),
            steepness=Decimal("0.4"),
        )
        p = Decimal("101.5")
        dp = Decimal("0.0001")
        q = demand.quantity_at_price(p)
        dq_dp = (demand.quantity_at_price(p + dp) - demand.quantity_at_price(p - dp)) / (Decimal("2") * dp)
        fd_eps = (dq_dp * p) / q
        self.assertAlmostEqual(float(demand.point_elasticity(p)), float(fd_eps), places=6)

    def test_order_book_clearing_and_arc_elasticity(self) -> None:
        book = OrderBookDemand(
            tranches=(
                OrderTranche("BID_1", Decimal("102"), Decimal("200")),
                OrderTranche("BID_2", Decimal("100"), Decimal("300")),
                OrderTranche("BID_3", Decimal("98"), Decimal("400")),
            ),
            price_band=Decimal("0.5"),
        )
        arc = arc_price_elasticity(book, Decimal("98"), Decimal("102"))
        self.assertLess(arc, Decimal("0"))
        clearing = solve_market_clearing(book, Decimal("450"), self.bond, self.market)
        self.assertAlmostEqual(float(book.quantity_at_price(clearing.clearing_clean_price)), 450.0, places=4)


if __name__ == "__main__":
    unittest.main()
