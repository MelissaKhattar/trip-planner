"""Destination ideas from a vague wish like "hot, beach vibes".

Uses Google Travel Explore through SerpApi (1 search, sometimes 2) to list
places you can fly to from your airports, then checks each place's usual
weather for your month with free historical data from Open-Meteo.

    python 1-trip-planner/discover.py          # suggest places, then pick
    python 1-trip-planner/discover.py list     # only list ideas, don't change the brief

Results are saved to shared/destination-ideas.json either way.

Limits worth knowing:
  Google can only filter by beaches, outdoors, museums, history and skiing.
  Other wishes (food, nightlife) fall back to Google's "popular" list.
  Google Explore only covers the next 6 months.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common.brief import SHARED, load_brief, now_iso, save_brief  # noqa: E402
from common import serpapi  # noqa: E402

IDEAS_PATH = SHARED / "destination-ideas.json"
WEATHER_URL = "https://archive-api.open-meteo.com/v1/archive"
SHOW = 8

# Google Travel Explore "interest" values, and the words that point to them.
INTERESTS = [
    ("/m/0b3yr", "beaches", ["beach", "sea", "swim", "island", "coast", "snorkel", "dive", "surf"]),
    ("/m/071k0", "skiing", ["ski", "snow", "snowboard", "winter sport"]),
    ("/g/11bc58l13w", "outdoors", ["outdoor", "nature", "hike", "hiking", "adventure", "mountain", "national park"]),
    ("/m/09cmq", "museums", ["museum", "art", "gallery", "culture"]),
    ("/m/03g3w", "history", ["history", "historic", "ruins", "castle", "old town"]),
]

HOT_WORDS = ["hot", "heat", "tropical", "sun", "sunny", "warm"]
COLD_WORDS = ["cold", "snow", "ski", "cool", "winter"]


def wish_text(brief: dict) -> str:
    parts = [brief.get("wishes") or "", " ".join(brief.get("vibe", [])), brief["constraints"].get("weather_notes", "")]
    return " ".join(parts).lower()


def pick_interests(text: str, limit: int = 2) -> list[tuple[str, str]]:
    found = [(code, name) for code, name, words in INTERESTS if any(w in text for w in words)]
    return found[:limit] or [("0", "popular")]


def temperature_rule(text: str) -> dict:
    """What 'hot' or 'cold' means in degrees (average daily high)."""
    if any(w in text for w in ("very hot", "really hot", "tropical", "scorching")):
        return {"min_high": 28, "label": "very hot (average high 28C or more)"}
    if any(w in text.split() for w in HOT_WORDS) or "hot" in text or "warm" in text:
        hot = "hot" in text or "sun" in text
        return {"min_high": 25 if hot else 21, "label": f"{'hot' if hot else 'warm'} (average high {25 if hot else 21}C or more)"}
    if any(w in text for w in COLD_WORDS):
        return {"max_high": 8, "label": "cold (average high 8C or less)"}
    return {"label": "no weather filter"}


def trip_month(brief: dict) -> tuple[int, int]:
    d = brief["dates"]
    if d["flexibility"] == "month" and d.get("month"):
        y, m = d["month"].split("-")
    else:
        y, m = d["depart"][:4], d["depart"][5:7]
    return int(y), int(m)


def months_ahead(y: int, m: int, today: date) -> int:
    return (y - today.year) * 12 + (m - today.month)


def travel_duration(brief: dict) -> int:
    n = (brief["trip_length_nights"]["min"] + brief["trip_length_nights"]["max"]) / 2
    return 1 if n <= 4 else (2 if n <= 9 else 3)


def explore_params(brief: dict, interest: str, today: date) -> tuple[dict, str | None]:
    y, m = trip_month(brief)
    ahead = months_ahead(y, m, today)
    warning = None
    month_param = m
    if ahead > 5:
        month_param = 0
        warning = (f"Your trip month is {ahead} months away and Google Explore only looks 6 months ahead, "
                   "so prices shown are for the next 6 months and only a rough guide. "
                   "The weather check still uses your real month.")
    elif ahead < 0:
        warning = "Your trip month is in the past. Update the dates in the brief."
    o = brief["origin"]
    p = {
        "engine": "google_travel_explore",
        "departure_id": ",".join([o["home_airport"]] + o.get("nearby_airports", [])),
        "currency": brief["budget"]["currency"],
        "hl": "en",
        "adults": brief["travelers"]["adults"],
        "month": month_param,
        "travel_duration": travel_duration(brief),
    }
    if brief["travelers"].get("children"):
        p["children"] = brief["travelers"]["children"]
    if interest != "0":
        p["interest"] = interest
    max_stops = brief["flights"].get("max_stops")
    if max_stops is not None:
        p["stops"] = {0: 1, 1: 2, 2: 3}.get(max_stops, 0)
    return p, warning


def parse_destinations(data: dict) -> list[dict]:
    out = []
    for d in data.get("destinations", []) or []:
        airport = d.get("destination_airport") or {}
        gps = d.get("gps_coordinates") or {}
        out.append({
            "name": d.get("name"),
            "country": d.get("country"),
            "airport": airport.get("code"),
            "lat": gps.get("latitude"),
            "lon": gps.get("longitude"),
            "flight_price": d.get("flight_price"),
            "hotel_price": d.get("hotel_price"),
            "start_date": d.get("start_date"),
            "end_date": d.get("end_date"),
            "stops": d.get("number_of_stops"),
            "flight_minutes": d.get("flight_duration"),
            "airline": d.get("airline"),
        })
    return out


def weather_year(trip_year: int, month: int, today: date) -> int:
    """The most recent year whose copy of this month is fully in the past."""
    y = trip_year - 1
    while (y, month) >= (today.year, today.month):
        y -= 1
    return y


def usual_weather(lat: float, lon: float, year: int, month: int, fake_dir: str | None = None) -> dict | None:
    if lat is None or lon is None:
        return None
    if fake_dir:
        path = Path(fake_dir) / "weather.json"
        data = json.loads(path.read_text(encoding="utf-8"))
    else:
        start = date(year, month, 1)
        end = date(year + (month == 12), month % 12 + 1, 1)
        end = date.fromordinal(end.toordinal() - 1)
        params = {
            "latitude": round(lat, 3), "longitude": round(lon, 3),
            "start_date": start.isoformat(), "end_date": end.isoformat(),
            "daily": "temperature_2m_max,precipitation_sum", "timezone": "auto",
        }
        url = WEATHER_URL + "?" + urllib.parse.urlencode(params)
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "trip-planner/1.0"}),
                                        timeout=30) as r:
                data = json.loads(r.read().decode("utf-8"))
        except Exception as e:  # weather is a nice to have, never fatal
            print(f"  (weather lookup failed: {e})")
            return None
    daily = data.get("daily") or {}
    highs = [t for t in daily.get("temperature_2m_max", []) if t is not None]
    rain = [p for p in daily.get("precipitation_sum", []) if p is not None]
    if not highs:
        return None
    return {
        "avg_high_c": round(sum(highs) / len(highs), 1),
        "rainy_days": sum(1 for p in rain if p >= 1.0),
        "days": len(highs),
        "based_on_year": year,
    }


def matches_weather(w: dict | None, rule: dict) -> bool | None:
    if not w:
        return None
    if "min_high" in rule:
        return w["avg_high_c"] >= rule["min_high"]
    if "max_high" in rule:
        return w["avg_high_c"] <= rule["max_high"]
    return True


def rank(ideas: list[dict], brief: dict) -> list[dict]:
    budget = brief["budget"].get("flights")

    def key(i):
        weather_ok = {True: 0, None: 1, False: 2}[i.get("weather_ok")]
        over_budget = 1 if (budget and i.get("flight_price") and i["flight_price"] > budget) else 0
        return (weather_ok, over_budget, i.get("flight_price") or 10**9)

    return sorted(ideas, key=key)


def discover(brief: dict, today: date | None = None) -> dict:
    today = today or date.today()
    text = wish_text(brief)
    rule = temperature_rule(text)
    interests = pick_interests(text)
    q = serpapi.load_quota()
    serpapi.load_env_file()
    serpapi.refresh_account(q)

    ideas: dict[str, dict] = {}
    warnings = []
    for code, name in interests:
        params, warning = explore_params(brief, code, today)
        if warning and warning not in warnings:
            warnings.append(warning)
        try:
            data = serpapi.search(params, "discover", q, fake_name=f"explore_{name}")
        except serpapi.BudgetExceeded as e:
            warnings.append(str(e))
            break
        finally:
            serpapi.save_quota(q)
        for d in parse_destinations(data):
            if d["airport"] and d["airport"] not in ideas:
                d["matched_interest"] = name
                ideas[d["airport"]] = d

    y, m = trip_month(brief)
    wy = weather_year(y, m, today)
    fake = os.environ.get("SERPAPI_FAKE_DIR")
    for d in ideas.values():
        d["weather"] = usual_weather(d["lat"], d["lon"], wy, m, fake)
        d["weather_ok"] = matches_weather(d["weather"], rule)

    ranked = rank(list(ideas.values()), brief)
    result = {
        "trip_id": brief.get("trip_id"),
        "created_at": now_iso(),
        "wish": text.strip(),
        "searched_for": [n for _, n in interests],
        "weather_rule": rule["label"],
        "month": f"{y}-{m:02d}",
        "currency": brief["budget"]["currency"],
        "warnings": warnings,
        "ideas": ranked,
        "note": "Flight prices come from Google Explore and are a rough guide. "
                "The daily flight search gives exact prices once you pick a place.",
    }
    IDEAS_PATH.parent.mkdir(parents=True, exist_ok=True)
    IDEAS_PATH.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return result


def print_ideas(result: dict, limit: int = SHOW) -> None:
    print(f"\nIdeas for: {result['wish'] or 'anything'}")
    print(f"Google category: {', '.join(result['searched_for'])}. Weather: {result['weather_rule']}.")
    for w in result["warnings"]:
        print(f"Note: {w}")
    cur = result["currency"]
    if not result["ideas"]:
        print("No ideas came back. Try a different wish or month.")
        return
    for i, d in enumerate(result["ideas"][:limit], 1):
        w = d.get("weather")
        weather = f"{w['avg_high_c']}C highs, {w['rainy_days']} rainy day{'s' if w['rainy_days'] != 1 else ''}" if w else "weather unknown"
        flag = {True: "", False: "  (weather doesn't match)", None: ""}[d.get("weather_ok")]
        price = f"flights about {d['flight_price']} {cur}" if d.get("flight_price") else "no flight price"
        hotel = f", hotels about {d['hotel_price']} {cur}/night" if d.get("hotel_price") else ""
        print(f"  {i}. {d['name']}, {d['country']} ({d['airport']}): {price}{hotel}, {weather}{flag}")


def choose_and_save(brief: dict, result: dict) -> bool:
    shown = result["ideas"][:SHOW]
    if not shown:
        return False
    raw = input("\nWhich ones should we track? Numbers separated by commas (Enter to skip): ").strip()
    if not raw:
        return False
    picks = []
    for part in raw.split(","):
        part = part.strip()
        if part.isdigit() and 1 <= int(part) <= len(shown):
            picks.append(shown[int(part) - 1])
    existing = {c["name"] for c in brief["destination"]["candidates"]}
    for d in picks:
        if d["name"] not in existing:
            brief["destination"]["candidates"].append({"name": d["name"], "airports": [d["airport"]]})
    if picks:
        brief["destination"]["help_choosing"] = False
    return bool(picks)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Suggest destinations that fit your wish")
    parser.add_argument("action", nargs="?", default="pick", choices=["pick", "list"])
    args = parser.parse_args(argv)

    brief = load_brief()
    if not brief:
        print("No trip brief yet. Run 1-trip-planner/planner.py first.")
        return 1
    try:
        result = discover(brief)
    except serpapi.SerpApiError as e:
        print(f"Search failed: {e}")
        return 1
    print_ideas(result)
    if args.action == "pick" and sys.stdin.isatty() and choose_and_save(brief, result):
        save_brief(brief)
        print("Added to your trip brief. The daily flight search will include them.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
