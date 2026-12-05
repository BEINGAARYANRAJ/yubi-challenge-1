import unittest
from datetime import date
from decimal import Decimal

from bond_engine.schedule import generate_cashflow_schedule
from bond_engine.types import (
    AmortizationStep,
    BondSpec,
    BondType,
    BusinessDayConvention,
    CouponStep,
    DayCountConvention,
    StubConvention,
)


class TestScheduleGeneration(unittest.TestCase):
    def test_stub_conventions_front_and_back(self) -> None:
        # 2Y1M bond semi-annual: 5 periods under SHORT_FRONT, 4 periods under LONG_FRONT
        short_front = BondSpec(
            bond_id="SF",
            issue_date=date(2025, 2, 1),
            maturity_date=date(2027, 3, 15),
            coupon_rate=Decimal("0.08"),
            frequency=2,
            stub_convention=StubConvention.SHORT_FRONT,
            eom_rule=False,
        )
        long_front = BondSpec(
            bond_id="LF",
            issue_date=date(2025, 2, 1),
            maturity_date=date(2027, 3, 15),
            coupon_rate=Decimal("0.08"),
            frequency=2,
            stub_convention=StubConvention.LONG_FRONT,
            eom_rule=False,
        )
        cfs_sf = generate_cashflow_schedule(short_front)
        cfs_lf = generate_cashflow_schedule(long_front)
        self.assertEqual(len(cfs_sf), 5)
        self.assertTrue(cfs_sf[0].is_stub)
        self.assertEqual(len(cfs_lf), 4)
        self.assertTrue(cfs_lf[0].is_stub)
        self.assertGreater(cfs_lf[0].year_fraction, Decimal("0.5"))

        long_back = BondSpec(
            bond_id="LB",
            issue_date=date(2025, 3, 15),
            maturity_date=date(2027, 4, 20),
            coupon_rate=Decimal("0.08"),
            frequency=2,
            stub_convention=StubConvention.LONG_BACK,
            eom_rule=False,
        )
        cfs_lb = generate_cashflow_schedule(long_back)
        self.assertTrue(cfs_lb[-1].is_stub)
        self.assertGreater(cfs_lb[-1].year_fraction, Decimal("0.5"))

    def test_eom_leap_year_snapping(self) -> None:
        spec = BondSpec(
            bond_id="EOM_LEAP",
            issue_date=date(2024, 2, 29),
            maturity_date=date(2026, 2, 28),
            coupon_rate=Decimal("0.07"),
            frequency=2,
            eom_rule=True,
            business_day_convention=BusinessDayConvention.UNADJUSTED,
        )
        cfs = generate_cashflow_schedule(spec)
        self.assertEqual([cf.accrual_end for cf in cfs], [
            date(2024, 8, 31),
            date(2025, 2, 28),
            date(2025, 8, 31),
            date(2026, 2, 28),
        ])

    def test_frn_cap_floor_and_step_up(self) -> None:
        frn = BondSpec(
            bond_id="FRN_CAP_FLOOR",
            issue_date=date(2026, 1, 1),
            maturity_date=date(2027, 1, 1),
            coupon_rate=Decimal("0.05"),
            frequency=4,
            bond_type=BondType.FLOATING,
            day_count=DayCountConvention.ACT_360,
            spread=Decimal("0.02"),
            floor_rate=Decimal("0.065"),
            cap_rate=Decimal("0.085"),
        )
        # Index 3% + 2% = 5% -> clamped to floor 6.5%
        cfs_low = generate_cashflow_schedule(frn, forward_rate_fn=lambda s, e: Decimal("0.03"))
        self.assertTrue(all(cf.coupon_rate == Decimal("0.065") for cf in cfs_low))
        # Index 8% + 2% = 10% -> clamped to cap 8.5%
        cfs_high = generate_cashflow_schedule(frn, forward_rate_fn=lambda s, e: Decimal("0.08"))
        self.assertTrue(all(cf.coupon_rate == Decimal("0.085") for cf in cfs_high))

        step_bond = BondSpec(
            bond_id="STEP",
            issue_date=date(2026, 1, 1),
            maturity_date=date(2028, 1, 1),
            coupon_rate=Decimal("0.06"),
            frequency=1,
            bond_type=BondType.STEP_UP,
            coupon_steps=(CouponStep(date(2027, 1, 1), Decimal("0.09")),),
        )
        cfs_step = generate_cashflow_schedule(step_bond)
        self.assertEqual(cfs_step[0].coupon_rate, Decimal("0.06"))
        self.assertEqual(cfs_step[1].coupon_rate, Decimal("0.09"))

    def test_amortizing_principal_conservation(self) -> None:
        amort = BondSpec(
            bond_id="AMORT",
            issue_date=date(2026, 1, 1),
            maturity_date=date(2029, 1, 1),
            face_value=Decimal("100"),
            coupon_rate=Decimal("0.08"),
            frequency=1,
            bond_type=BondType.AMORTIZING,
            business_day_convention=BusinessDayConvention.UNADJUSTED,
            amortization_schedule=(
                AmortizationStep(date(2027, 1, 1), Decimal("30")),
                AmortizationStep(date(2028, 1, 1), Decimal("30")),
            ),
        )
        cfs = generate_cashflow_schedule(amort)
        self.assertEqual(sum(cf.principal_amount for cf in cfs), Decimal("100"))
        self.assertEqual(cfs[0].notional_start, Decimal("100"))
        self.assertEqual(cfs[1].notional_start, Decimal("70"))
        self.assertEqual(cfs[2].notional_start, Decimal("40"))
        self.assertEqual(cfs[2].principal_amount, Decimal("40"))


if __name__ == "__main__":
    unittest.main()
