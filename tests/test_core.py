"""Quick checks that run without any API key: python -m unittest discover tests"""

import json
import os
import sys
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "2-flight-search"))
sys.path.insert(0, str(ROOT / "1-trip-planner"))

import search  # noqa: E402
import discover  # noqa: E402
from common.brief import validate_brief  # noqa: E402

BRIEF = json.loads((ROOT / "shared" / "trip-brief.example.json").read_text())
FIX = ROOT / "tests" / "fixtures"


class TestBrief(unittest.TestCase):
    def test_example_is_valid(self):
        self.assertEqual(validate_brief(BRIEF), [])


class TestDates(unittest.TestCase):
    def test_pairs_respect_night_range(self):
        pairs = search.all_date_pairs(BRIEF, today=date(2026, 11, 30))
        self.assertTrue(pairs)
        for a, b in pairs:
            n = (date.fromisoformat(b) - date.fromisoformat(a)).days
            self.assertTrue(7 <= n <= 10)

    def test_past_dates_dropped(self):
        self.assertEqual(search.all_date_pairs(BRIEF, today=date(2027, 6, 1)), [])

    def test_weekly_plan_fits_budget(self):
        plan = search.plan_weekly(BRIEF, today=date(2026, 11, 30))
        self.assertLessEqual(len(plan), search.WEEKLY_SEARCHES)


class TestFilters(unittest.TestCase):
    def test_deal_breakers(self):
        data = json.loads((FIX / "round_trip.json").read_text())
        item = search.round_trip(BRIEF, BRIEF["destination"]["candidates"][0], "2027-05-10", "2027-05-19", "t")
        rec = search.summarize(data, item, BRIEF)
        self.assertEqual(rec["dropped"], {"airline to avoid": 1, "red eye": 1})
        self.assertEqual(rec["lowest_price"], 430)
        self.assertEqual(rec["google"]["price_level"], "typical")


class TestMonths(unittest.TestCase):
    def test_several_months(self):
        b = json.loads(json.dumps(BRIEF))
        b["dates"].update({"flexibility": "month", "months": ["2027-02", "2027-04"], "month": "2027-02"})
        self.assertEqual(validate_brief(b), [])
        months = {p[0][:7] for p in search.all_date_pairs(b, today=date(2026, 11, 30))}
        self.assertEqual(months, {"2027-02", "2027-04"})


class TestDiscover(unittest.TestCase):
    def test_suggestions_keep_own_places(self):
        b = json.loads(json.dumps(BRIEF))
        result = {"wish": "hot", "ideas": [
            {"name": "Lisbon", "airport": "LIS", "weather_ok": True, "weather": None},
            {"name": "Faro", "airport": "FAO", "weather_ok": True, "weather": None},
            {"name": "Oslo", "airport": "OSL", "weather_ok": False, "weather": None},
            {"name": "Crete", "airport": "HER", "weather_ok": None, "weather": None}]}
        picks = discover.add_suggestions(b, result)
        self.assertEqual([p["name"] for p in picks], ["Faro", "Crete"])
        self.assertEqual([c["name"] for c in b["destination"]["candidates"]], ["Lisbon", "Porto", "Faro", "Crete"])

    def test_wish_mapping(self):
        self.assertEqual(discover.pick_interests("hot beach vibes")[0][1], "beaches")
        self.assertEqual(discover.pick_interests("good food")[0][1], "popular")
        self.assertEqual(discover.temperature_rule("hot, beach")["min_high"], 25)

    def test_weather_year_is_in_the_past(self):
        self.assertEqual(discover.weather_year(2027, 5, date(2026, 11, 30)), 2026)
        self.assertEqual(discover.weather_year(2027, 12, date(2026, 11, 30)), 2025)


if __name__ == "__main__":
    unittest.main()
