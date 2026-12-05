import unittest
from datetime import date, datetime
from decimal import Decimal

from bond_engine.benchmark import build_synthetic_market
from bond_engine.pricing import price_bond
from bond_engine.types import (
    BondSpec,
    BondType,
    BusinessDayConvention,
    DayCountConvention,
    OptionScheduleItem,
    OptionType,
)


class TestPricingAndRiskParity(unittest.TestCase):
    def setUp(self) -> None:
        self.market = build_synthetic_market(date(2026, 12, 4))

    def test_par_bond_exact_parity_on_coupon_date(self) -> None:
        bond = BondSpec(
            bond_id="PAR_BOND",
            issue_date=date(2026, 12, 4),
            maturity_date=date(2031, 12, 4),
            face_value=Decimal("100"),
            coupon_rate=Decimal("0.08"),
            frequency=2,
            day_count=DayCountConvention.THIRTY_360_US,
            business_day_convention=BusinessDayConvention.UNADJUSTED,
            settlement_days=0,
        )
        res = price_bond(bond, self.market, settlement_date=date(2026, 12, 4), flat_yield=Decimal("0.08"))
        self.assertEqual(res.accrued_interest, Decimal("0.00000000"))
        self.assertAlmostEqual(float(res.clean_price), 100.0, places=7)
        self.assertAlmostEqual(float(res.dirty_price), 100.0, places=7)

    def test_zero_coupon_closed_form_parity(self) -> None:
        zcb = BondSpec(
            bond_id="ZCB_5Y",
            issue_date=date(2026, 12, 4),
            maturity_date=date(2031, 12, 4),
            face_value=Decimal("100"),
            coupon_rate=Decimal("0"),
            frequency=0,
            bond_type=BondType.ZERO_COUPON,
            day_count=DayCountConvention.ACT_365F,
            business_day_convention=BusinessDayConvention.UNADJUSTED,
            settlement_days=0,
        )
        y = Decimal("0.075")
        res = price_bond(zcb, self.market, settlement_date=date(2026, 12, 4), flat_yield=y)
        t = (date(2031, 12, 4) - date(2026, 12, 4)).days / 365.0
        expected_p = 100.0 / ((1.0 + float(y)) ** t)
        self.assertAlmostEqual(float(res.clean_price), expected_p, places=6)
        self.assertAlmostEqual(float(res.macaulay_duration), t, places=6)

    def test_ytm_and_z_spread_round_trip(self) -> None:
        bond = BondSpec(
            bond_id="ROUNDTRIP",
            issue_date=date(2025, 6, 15),
            maturity_date=date(2032, 6, 15),
            face_value=Decimal("100"),
            coupon_rate=Decimal("0.085"),
            frequency=2,
            day_count=DayCountConvention.ACT_ACT_ICMA,
            credit_sector="IG_CORP",
        )
        target_z = Decimal("0.0125")
        r1 = price_bond(bond, self.market, z_spread=target_z)
        r2 = price_bond(bond, self.market, market_clean_price=r1.clean_price)
        self.assertAlmostEqual(float(r2.ytm), float(r1.ytm), places=8)
        self.assertAlmostEqual(float(r2.z_spread), float(target_z), places=8)

    def test_duration_and_convexity_finite_diff_parity(self) -> None:
        bond = BondSpec(
            bond_id="GREEKS",
            issue_date=date(2025, 5, 1),
            maturity_date=date(2035, 5, 1),
            face_value=Decimal("100"),
            coupon_rate=Decimal("0.078"),
            frequency=2,
            day_count=DayCountConvention.THIRTY_360_US,
        )
        y0 = Decimal("0.072")
        dy = Decimal("0.0005")
        r0 = price_bond(bond, self.market, flat_yield=y0)
        rp = price_bond(bond, self.market, flat_yield=y0 + dy)
        rm = price_bond(bond, self.market, flat_yield=y0 - dy)

        fd_mod_dur = -(float(rp.dirty_price) - float(rm.dirty_price)) / (2.0 * float(dy) * float(r0.dirty_price))
        fd_conv = (float(rp.dirty_price) + float(rm.dirty_price) - 2.0 * float(r0.dirty_price)) / (
            float(r0.dirty_price) * (float(dy) ** 2)
        )
        self.assertAlmostEqual(float(r0.modified_duration), fd_mod_dur, places=4)
        self.assertAlmostEqual(float(r0.convexity), fd_conv, places=3)

    def test_callable_bond_ytw_below_ytm_when_trading_at_premium(self) -> None:
        callable_bond = BondSpec(
            bond_id="CALL_PREM",
            issue_date=date(2025, 1, 15),
            maturity_date=date(2032, 1, 15),
            face_value=Decimal("100"),
            coupon_rate=Decimal("0.095"),
            frequency=2,
            option_schedule=(OptionScheduleItem(date(2028, 1, 15), Decimal("101.00"), OptionType.CALL),),
        )
        res = price_bond(callable_bond, self.market, market_clean_price=Decimal("106.50"))
        self.assertIsNotNone(res.yield_to_worst)
        self.assertLess(res.yield_to_worst, res.ytm)
        self.assertEqual(res.worst_workout_date, date(2028, 1, 15))

    def test_ex_dividend_negative_accrued(self) -> None:
        bond = BondSpec(
            bond_id="EXDIV",
            issue_date=date(2026, 6, 15),
            maturity_date=date(2029, 6, 15),
            face_value=Decimal("100"),
            coupon_rate=Decimal("0.08"),
            frequency=2,
            ex_dividend_days=14,
            business_day_convention=BusinessDayConvention.UNADJUSTED,
        )
        # Settlement 5 days before coupon payment 2026-12-15 is inside ex-dividend window
        res = price_bond(bond, self.market, settlement_date=date(2026, 12, 10), flat_yield=Decimal("0.08"))
        self.assertLess(res.accrued_interest, Decimal("0"))
        self.assertEqual(res.dirty_price - res.clean_price, res.accrued_interest)


if __name__ == "__main__":
    unittest.main()
