"""Destination ideas from a vague wish like "hot, beach vibes".

Uses Google Travel Explore through SerpApi (1 search, sometimes 2) to list
places you can fly to from your airports, then checks each place's usual
weather for your month with free historical data from Open-Meteo.

    python 1-trip-planner/discover.py          # suggest places, then pick
    python 1-trip-planner/discover.py list     # only list ideas, don't change the brief
    python 1-trip-planner/discover.py auto     # add the best 2 ideas next to your own places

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

from common.brief import SHARED, load_brief, now_iso, save_brief, trip_months  # noqa: E402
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
    if any(w in text for w in HOT_WORDS):
        hot = any(w in text.split() or w + "," in text for w in ("hot", "heat"))
        return {"min_high": 25 if hot else 21, "label": f"{'hot' if hot else 'warm'} (average high {25 if hot else 21}C or more)"}
    if any(w in text for w in COLD_WORDS):
        return {"max_high": 8, "label": "cold (average high 8C or less)"}
    return {"label": "no weather filter"}


def trip_month_list(brief: dict) -> list[tuple[int, int]]:
    d = brief["dates"]
    if d["flexibility"] == "month" and trip_months(brief):
        return [(int(x[:4]), int(x[5:7])) for x in trip_months(brief)]
    return [(int(d["depart"][:4]), int(d["depart"][5:7]))]


def months_ahead(y: int, m: int, today: date) -> int:
    return (y - today.year) * 12 + (m - today.month)


def travel_duration(brief: dict) -> int:
    n = (brief["trip_length_nights"]["min"] + brief["trip_length_nights"]["max"]) / 2
    return 1 if n <= 4 else (2 if n <= 9 else 3)


# Wider areas to search when you want warmth in the northern winter, because
# Google's default list from Europe is mostly European cities. Freebase ids.
WARM_WINTER_AREAS = [
    ("/m/06mkj", "Spain (incl. Canary Islands)"),
    ("/m/0dg3n1", "Africa"),
    ("/m/04wsz", "Middle East"),
    ("/m/0261m", "Caribbean"),
]
WINTER_MONTHS = {11, 12, 1, 2, 3}
MAX_DISCOVER_SEARCHES = 4


def search_targets(brief: dict, text: str, rule: dict) -> list[tuple[str, str, str | None, str]]:
    """(interest code, interest name, area id, area name) for each Explore search to run."""
    interests = pick_interests(text)
    months = {m for _, m in trip_month_list(brief)}
    if rule.get("min_high") and months <= WINTER_MONTHS:
        code, name = interests[0]
        return [(code, name, area, area_name) for area, area_name in WARM_WINTER_AREAS][:MAX_DISCOVER_SEARCHES]
    return [(code, name, None, "anywhere") for code, name in interests][:MAX_DISCOVER_SEARCHES]


def explore_params(brief: dict, interest: str, today: date, area: str | None = None) -> tuple[dict, str | None]:
    months = trip_month_list(brief)
    y, m = months[0]
    ahead = max(months_ahead(yy, mm, today) for yy, mm in months)
    warning = None
    # Several months: let Google look across its whole window (next 6 months) in one search.
    month_param = m if len(months) == 1 else 0
    if ahead > 5:
        month_param = 0
        warning = (f"Your latest trip month is {ahead} months away and Google Explore only looks 6 months ahead, "
                   "so prices shown are for the next 6 months and only a rough guide. "
                   "The weather check still uses your real month.")
    elif min(months_ahead(yy, mm, today) for yy, mm in months) < 0:
        warning = "One of your trip months is in the past. Update the dates in the brief."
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
    if area:
        p["arrival_area_id"] = area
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
        data = None
        for attempt in range(2):
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "trip-planner/1.0"})
                with urllib.request.urlopen(req, timeout=30) as r:
                    data = json.loads(r.read().decode("utf-8"))
                break
            except Exception as e:  # weather is a nice to have, never fatal
                if attempt == 1:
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
    targets = search_targets(brief, text, rule)
    q = serpapi.load_quota()
    serpapi.load_env_file()
    serpapi.refresh_account(q)

    ideas: dict[str, dict] = {}
    warnings = []
    for code, name, area, area_name in targets:
        params, warning = explore_params(brief, code, today, area)
        if warning and warning not in warnings:
            warnings.append(warning)
        try:
            data = serpapi.search(params, "discover", q, fake_name=f"explore_{name}")
        except serpapi.BudgetExceeded as e:
            warnings.append(str(e))
            break
        except serpapi.SerpApiError as e:
            warnings.append(f"Search for {name} in {area_name} failed: {e}")
            continue
        finally:
            serpapi.save_quota(q)
        for d in parse_destinations(data):
            if d["airport"] and d["airport"] not in ideas:
                d["matched_interest"] = name
                d["area"] = area_name
                ideas[d["airport"]] = d

    months = trip_month_list(brief)
    fake = os.environ.get("SERPAPI_FAKE_DIR")
    # Weather for the 30 cheapest places is plenty, and keeps the run quick.
    for d in sorted(ideas.values(), key=lambda i: i.get("flight_price") or 10**9)[:30]:
        # Check the usual weather in each of your months and keep the best match.
        by_month = []
        for y, m in months:
            w = usual_weather(d["lat"], d["lon"], weather_year(y, m, today), m, fake)
            if w:
                w["month"] = f"{y}-{m:02d}"
                by_month.append(w)
        matching = [w for w in by_month if matches_weather(w, rule)]
        best = (matching or by_month or [None])[0]
        if best and "min_high" in rule and by_month:
            best = max(matching or by_month, key=lambda w: w["avg_high_c"])
        d["weather"] = best
        d["weather_by_month"] = by_month
        d["weather_ok"] = matches_weather(best, rule)
        d["good_months"] = [w["month"] for w in matching]

    ranked = rank(list(ideas.values()), brief)
    result = {
        "trip_id": brief.get("trip_id"),
        "created_at": now_iso(),
        "wish": text.strip(),
        "searched_for": sorted({t[1] for t in targets}),
        "areas": [t[3] for t in targets],
        "weather_rule": rule["label"],
        "months": [f"{y}-{m:02d}" for y, m in months],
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
    print(f"Google category: {', '.join(result['searched_for'])} in {', '.join(result.get('areas', ['anywhere']))}. "
          f"Weather: {result['weather_rule']}.")
    for w in result["warnings"]:
        print(f"Note: {w}")
    cur = result["currency"]
    if not result["ideas"]:
        print("No ideas came back. Try a different wish or month.")
        return
    for i, d in enumerate(result["ideas"][:limit], 1):
        w = d.get("weather")
        when = f" in {w['month']}" if w and len(result.get("months", [])) > 1 else ""
        weather = f"{w['avg_high_c']}C highs{when}, {w['rainy_days']} rainy day{'s' if w['rainy_days'] != 1 else ''}" if w else "weather unknown"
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


AUTO_PICKS = 2


def add_suggestions(brief: dict, result: dict, count: int = AUTO_PICKS) -> list[dict]:
    """Track the best ideas alongside your own places. Old suggestions are replaced, your own places stay."""
    own = [c for c in brief["destination"]["candidates"] if not c.get("suggested")]
    own_names = {c["name"].lower() for c in own}
    own_airports = {a for c in own for a in c.get("airports", [])}
    picks = []
    for d in result["ideas"]:
        if len(picks) >= count:
            break
        if d.get("weather_ok") is False:
            continue
        if d["name"].lower() in own_names or d["airport"] in own_airports:
            continue
        picks.append({"name": d["name"], "airports": [d["airport"]], "suggested": True,
                      "why": f"matches '{result['wish'] or 'your mood'}'"
                             + (f", about {d['weather']['avg_high_c']}C" if d.get("weather") else "")})
    if not picks:
        # Nothing fully matched the weather: offer the warmest (or coolest) places instead, and say so.
        rule_min = "above" if "min_high" in result.get("weather_rule", "") or "or more" in result.get("weather_rule", "") else None
        with_w = [d for d in result["ideas"] if d.get("weather") and d["name"].lower() not in own_names
                  and d["airport"] not in own_airports]
        with_w.sort(key=lambda d: -d["weather"]["avg_high_c"] if rule_min else d["weather"]["avg_high_c"])
        for d in with_w[:count]:
            picks.append({"name": d["name"], "airports": [d["airport"]], "suggested": True,
                          "why": f"closest to your weather wish, about {d['weather']['avg_high_c']}C"})
    brief["destination"]["candidates"] = own + picks
    return picks


EXPLORE_BASIS_PATH = SHARED / "explore-basis.json"


def calibrate(brief: dict, today: date | None = None) -> int:
    """Run the same Explore search for everyone and for 1 adult, and compare prices (2 searches)."""
    today = today or date.today()
    text = wish_text(brief)
    code, name, area, _ = search_targets(brief, text, temperature_rule(text))[0]
    params, _ = explore_params(brief, code, today, area)
    pax = brief["travelers"]["adults"] + brief["travelers"].get("children", 0)
    q = serpapi.load_quota()
    serpapi.load_env_file()
    try:
        everyone = parse_destinations(serpapi.search(params, "discover", q, fake_name=f"explore_{name}"))
        solo = {**params, "adults": 1}
        solo.pop("children", None)
        one = parse_destinations(serpapi.search(solo, "discover", q, fake_name=f"explore_{name}"))
    finally:
        serpapi.save_quota(q)
    one_by_airport = {d["airport"]: d for d in one if d.get("flight_price")}
    ratios = [d["flight_price"] / one_by_airport[d["airport"]]["flight_price"]
              for d in everyone if d.get("flight_price") and d["airport"] in one_by_airport]
    if not ratios:
        print("No matching places to compare.")
        return 1
    ratios.sort()
    median = ratios[len(ratios) // 2]
    is_total = median > 1 + (pax - 1) * 0.5
    EXPLORE_BASIS_PATH.write_text(json.dumps({
        "price_is_total": is_total, "median_ratio": round(median, 2), "compared": len(ratios),
        "passengers": pax, "checked_at": now_iso(),
    }, indent=2) + "\n", encoding="utf-8")
    print(f"Compared {len(ratios)} places, median ratio {median:.2f}: Explore prices are "
          f"{'the TOTAL for all passengers' if is_total else 'PER PERSON'}.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Suggest destinations that fit your wish")
    parser.add_argument("action", nargs="?", default="pick", choices=["pick", "list", "auto", "calibrate"])
    args = parser.parse_args(argv)

    brief = load_brief()
    if not brief:
        print("No trip brief yet. Run 1-trip-planner/planner.py first.")
        return 1
    if args.action == "calibrate":
        return calibrate(brief)
    try:
        result = discover(brief)
    except serpapi.SerpApiError as e:
        print(f"Search failed: {e}")
        return 1
    print_ideas(result)
    if args.action == "auto":
        picks = add_suggestions(brief, result)
        save_brief(brief)
        names = ", ".join(p["name"] for p in picks) or "none matched"
        print(f"Tracking these suggestions next to your own places: {names}")
        return 0
    if args.action == "pick" and sys.stdin.isatty() and choose_and_save(brief, result):
        save_brief(brief)
        print("Added to your trip brief. The daily flight search will include them.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
