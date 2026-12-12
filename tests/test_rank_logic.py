import unittest
from datetime import date, datetime

import support  # noqa: F401

try:
    from rank_view import daily_ranks, prior_day
except ImportError:  # tkinter is missing in some Python builds
    daily_ranks = None
from core import JST


def stamp(day, hour):
    return int(datetime(2026, 12, day, hour, tzinfo=JST).timestamp())


@unittest.skipIf(daily_ranks is None, "tkinter is not available")
class DailyRanksTest(unittest.TestCase):
    def test_last_measured_value_per_engine_and_day(self):
        points = [(stamp(1, 9), 5, -1, 0), (stamp(1, 18), 3, -2, 7), (stamp(2, 0), 0, 0, 0)]
        days = daily_ranks(points)
        first = date(2026, 12, 1).toordinal()
        self.assertEqual(days[first], (3, -1, 7))
        self.assertEqual(days[first + 1], (None, None, None))

    def test_jst_day_boundary(self):
        late = int(datetime(2026, 11, 30, 15, 30, tzinfo=JST).timestamp()) + 9 * 3600  # 00:30 JST Dec 1
        self.assertIn(date(2026, 12, 1).toordinal(), daily_ranks([(late, 1, 1, 1)]))

    def test_prior_day_leap_year(self):
        self.assertIsNone(prior_day(date(2028, 2, 29).toordinal()))
        self.assertEqual(prior_day(date(2027, 3, 1).toordinal()), date(2026, 3, 1).toordinal())


if __name__ == "__main__":
    unittest.main()
