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
sys.path.insert(0, str(ROOT / "5-overview"))
import alerts  # noqa: E402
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


def _rec(day, price, level="typical", dest="Lisbon"):
    return {"checked_at": f"{day}T06:00:00+00:00", "kind": "round_trip", "destination": dest, "depart": "2027-05-10",
            "return": "2027-05-19", "lowest_price": price, "passengers": 2, "price_is_total": True,
            "lowest_price_per_person": price / 2, "google": {"price_level": level}, "top": []}


class TestAlerts(unittest.TestCase):
    def test_target_and_google_low(self):
        recs = [_rec("2026-12-01", 600, "low")]
        types = {a["type"] for a in alerts.find_alerts(BRIEF, recs, "2026-12-01")}
        self.assertEqual(types, {"below_target", "google_low"})  # 300 pp <= 350 target

    def test_rising(self):
        recs = [_rec(f"2026-12-0{i}", p) for i, p in [(1, 800), (2, 820), (3, 850), (4, 900)]]
        types = {a["type"] for a in alerts.find_alerts(BRIEF, recs, "2026-12-04")}
        self.assertIn("rising", types)

    def test_below_own_average(self):
        recs = [_rec(f"2026-12-{i:02d}", 900 if i % 2 else 940) for i in range(1, 9)] + [_rec("2026-12-09", 720)]
        types = {a["type"] for a in alerts.find_alerts(BRIEF, recs, "2026-12-09")}
        self.assertIn("below_average", types)

    def test_no_repeat(self):
        a = {"type": "below_target", "dest": "Lisbon", "price": 300}
        state = {"below_target|Lisbon": {"price": 300, "day": "2026-12-01"}}
        self.assertFalse(alerts.should_send(a, state, "2026-12-02"))
        self.assertTrue(alerts.should_send({**a, "price": 290}, state, "2026-12-02"))
        self.assertTrue(alerts.should_send(a, state, "2026-12-08"))


if __name__ == "__main__":
    unittest.main()
