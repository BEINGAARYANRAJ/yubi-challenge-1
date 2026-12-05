import unittest
from datetime import date
from decimal import Decimal

from bond_engine.calendar import HolidayCalendar
from bond_engine.daycount import year_fraction
from bond_engine.types import BusinessDayConvention, DayCountConvention


class TestDayCountAndCalendar(unittest.TestCase):
    def test_act_360_and_act_365f(self) -> None:
        d1, d2 = date(2026, 1, 15), date(2026, 7, 15)  # 181 days
        self.assertEqual(
            year_fraction(d1, d2, DayCountConvention.ACT_360),
            Decimal("181") / Decimal("360"),
        )
        self.assertEqual(
            year_fraction(d1, d2, DayCountConvention.ACT_365F),
            Decimal("181") / Decimal("365"),
        )

    def test_act_act_isda_across_leap_boundary(self) -> None:
        # 2024 is leap (366 days), 2025 is non-leap (365 days)
        d1, d2 = date(2024, 7, 1), date(2025, 7, 1)
        expected = Decimal("184") / Decimal("366") + Decimal("181") / Decimal("365")
        actual = year_fraction(d1, d2, DayCountConvention.ACT_ACT_ISDA)
        self.assertAlmostEqual(float(actual), float(expected), places=12)

    def test_act_act_icma_regular_and_long_front_stub(self) -> None:
        # Regular semi-annual period
        reg = year_fraction(
            date(2026, 3, 15),
            date(2026, 9, 15),
            DayCountConvention.ACT_ACT_ICMA,
            frequency=2,
            ref_start=date(2026, 3, 15),
            ref_end=date(2026, 9, 15),
        )
        self.assertEqual(reg, Decimal("0.5"))

        # Long front stub: 9 months ending 2026-09-15
        long_stub = year_fraction(
            date(2025, 12, 15),
            date(2026, 9, 15),
            DayCountConvention.ACT_ACT_ICMA,
            frequency=2,
            ref_start=date(2025, 12, 15),
            ref_end=date(2026, 9, 15),
            is_front_stub=True,
        )
        self.assertTrue(Decimal("0.74") < long_stub < Decimal("0.76"))

    def test_thirty_360_us_and_euro_feb_edge_cases(self) -> None:
        # US 30/360 adjusts Feb last day to 30 when both are EOM
        f_us = year_fraction(date(2024, 2, 29), date(2024, 3, 31), DayCountConvention.THIRTY_360_US)
        self.assertEqual(f_us, Decimal("30") / Decimal("360"))

        # 30E/360 does not treat Feb 29 as 30
        f_eu = year_fraction(date(2024, 2, 29), date(2024, 3, 31), DayCountConvention.THIRTY_E_360)
        self.assertEqual(f_eu, Decimal("31") / Decimal("360"))

    def test_modified_following_month_boundary(self) -> None:
        cal = HolidayCalendar()
        # 2026-10-31 is Saturday -> Following would be Nov 2 (crosses month), so Modified Following -> Friday Oct 30
        adj = cal.adjust(date(2026, 10, 31), BusinessDayConvention.MODIFIED_FOLLOWING)
        self.assertEqual(adj, date(2026, 10, 30))


if __name__ == "__main__":
    unittest.main()
