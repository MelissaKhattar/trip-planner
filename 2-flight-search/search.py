"""Module 2: Flight search.

Reads shared/trip-brief.json, searches Google Flights through SerpApi,
and appends every result to shared/price-log/<trip_id>.jsonl.

    python 2-flight-search/search.py daily    # narrow check of the best 3 date options
    python 2-flight-search/search.py weekly   # wider scan: date grid, one ways, open jaw
    python 2-flight-search/search.py plan     # show what would be searched, spends nothing

Budget: daily uses 3 searches, weekly uses up to 20. See common/serpapi.py
for the monthly stop.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common.brief import SHARED, load_brief, now_iso, trip_months, validate_brief  # noqa: E402
from common import serpapi  # noqa: E402

PRICE_LOG_DIR = SHARED / "price-log"
WATCHLIST_PATH = SHARED / "flight-watchlist.json"

DAILY_SEARCHES = 3
WEEKLY_SEARCHES = 20
WEEKLY_GRID_SHARE = 14  # the rest goes to one way pairs and open jaw

TRAVEL_CLASS = {"economy": 1, "premium_economy": 2, "business": 3, "first": 4}
# Our brief says "max stops"; SerpApi's stops parameter: 1 nonstop, 2 up to 1 stop, 3 up to 2 stops, 0 any.
STOPS_PARAM = {0: 1, 1: 2, 2: 3}

# Whether Google's price covers all passengers or one person. Checked once
# with "search.py calibrate" (2 searches) and saved in shared/price-basis.json.
# Until then we assume it's the total. Raw prices are always stored as is.
PRICE_BASIS_PATH = SHARED / "price-basis.json"


def _price_is_total() -> bool:
    if PRICE_BASIS_PATH.exists():
        return bool(json.loads(PRICE_BASIS_PATH.read_text(encoding="utf-8")).get("price_is_total", True))
    return True


PRICE_IS_TOTAL_FOR_ALL_PASSENGERS = _price_is_total()


# ==== date planning ====


def _d(s: str) -> date:
    return date.fromisoformat(s)


def all_date_pairs(brief: dict, today: date | None = None) -> list[tuple[str, str]]:
    """Every (depart, return) pair the brief allows, in the future, within the night range."""
    today = today or date.today()
    first_ok = today + timedelta(days=1)
    dates = brief["dates"]
    nmin, nmax = brief["trip_length_nights"]["min"], brief["trip_length_nights"]["max"]

    if dates["flexibility"] == "month":
        departs = []
        for ym in trip_months(brief):
            y, m = map(int, ym.split("-"))
            start = date(y, m, 1)
            end = date(y + (m == 12), (m % 12) + 1, 1) - timedelta(days=1)
            departs += [start + timedelta(days=i) for i in range((end - start).days + 1)]
        pairs = [(d, d + timedelta(days=n)) for d in departs for n in range(nmin, nmax + 1)]
    else:
        dep, ret = _d(dates["depart"]), _d(dates["return"])
        k = dates.get("plus_minus_days", 0) if dates["flexibility"] == "plus_minus" else 0
        pairs = []
        for i in range(-k, k + 1):
            for j in range(-k, k + 1):
                a, b = dep + timedelta(days=i), ret + timedelta(days=j)
                if dates["flexibility"] == "exact" or nmin <= (b - a).days <= nmax:
                    pairs.append((a, b))

    pairs = [(a, b) for a, b in pairs if a >= first_ok and b > a]
    pairs.sort(key=lambda p: (p[0], p[1]))
    return [(a.isoformat(), b.isoformat()) for a, b in pairs]


def ideal_pair(brief: dict, pairs: list[tuple[str, str]]) -> tuple[str, str] | None:
    """The pair closest to what they asked for."""
    if not pairs:
        return None
    d = brief["dates"]
    if d["flexibility"] == "month":
        target_n = (brief["trip_length_nights"]["min"] + brief["trip_length_nights"]["max"]) // 2
        mids = [_d(m + "-15") for m in trip_months(brief)]
        return min(pairs, key=lambda p: (min(abs((_d(p[0]) - mid).days) for mid in mids),
                                         abs((_d(p[1]) - _d(p[0])).days - target_n)))
    dep, ret = _d(d["depart"]), _d(d["return"])
    return min(pairs, key=lambda p: abs((_d(p[0]) - dep).days) + abs((_d(p[1]) - ret).days))


def spread_sample(pairs: list, n: int, rotation: int = 0) -> list:
    """Pick n pairs spread evenly through the grid. Rotation shifts the picks each week
    so that over several weeks the whole grid gets covered."""
    if n <= 0 or not pairs:
        return []
    if len(pairs) <= n:
        return list(pairs)
    step = len(pairs) / n
    offset = (rotation % max(1, int(step))) if step >= 1 else 0
    picks = []
    for i in range(n):
        idx = int(i * step) + offset
        picks.append(pairs[min(idx, len(pairs) - 1)])
    return list(dict.fromkeys(picks))


# ==== building searches ====


def base_params(brief: dict) -> dict:
    f = brief["flights"]
    p = {
        "engine": "google_flights",
        "currency": brief["budget"]["currency"],
        "hl": "en",
        "adults": brief["travelers"]["adults"],
        "travel_class": TRAVEL_CLASS[f["cabin"]],
        "stops": STOPS_PARAM.get(f["max_stops"], 0),
    }
    if brief["travelers"].get("children"):
        p["children"] = brief["travelers"]["children"]
    if f.get("max_layover_hours") and f["max_stops"] != 0:
        p["layover_duration"] = f"0,{int(f['max_layover_hours']) * 60}"
    return p


def origins(brief: dict) -> str:
    o = brief["origin"]
    return ",".join([o["home_airport"]] + [a for a in o["nearby_airports"] if a != o["home_airport"]])


def round_trip(brief, cand, dep, ret, label) -> dict:
    return {
        "kind": "round_trip",
        "label": label,
        "destination": cand["name"],
        "depart": dep,
        "return": ret,
        "params": {**base_params(brief), "type": 1, "departure_id": origins(brief),
                   "arrival_id": ",".join(cand["airports"]), "outbound_date": dep, "return_date": ret},
    }


def one_way(brief, cand, day, direction, label) -> dict:
    o, d = origins(brief), ",".join(cand["airports"])
    frm, to = (o, d) if direction == "out" else (d, o)
    return {
        "kind": f"one_way_{direction}",
        "label": label,
        "destination": cand["name"],
        "depart": day if direction == "out" else None,
        "return": day if direction == "back" else None,
        "params": {**base_params(brief), "type": 2, "departure_id": frm, "arrival_id": to, "outbound_date": day},
    }


def open_jaw(brief, into, out_of, dep, ret, label) -> dict:
    legs = [
        {"departure_id": origins(brief), "arrival_id": ",".join(into["airports"]), "date": dep},
        {"departure_id": ",".join(out_of["airports"]), "arrival_id": origins(brief), "date": ret},
    ]
    return {
        "kind": "open_jaw",
        "label": label,
        "destination": f"{into['name']} in, {out_of['name']} out",
        "depart": dep,
        "return": ret,
        "params": {**base_params(brief), "type": 3, "multi_city_json": json.dumps(legs)},
    }


def load_watchlist() -> dict | None:
    if WATCHLIST_PATH.exists():
        return json.loads(WATCHLIST_PATH.read_text(encoding="utf-8"))
    return None


def plan_daily(brief: dict, today: date | None = None) -> list[dict]:
    """The best 3 options from the last weekly scan, or sensible defaults before the first one."""
    cands = [c for c in brief["destination"]["candidates"] if c.get("airports")]
    pairs = all_date_pairs(brief, today)
    if not cands or not pairs:
        return []
    valid = set(pairs)
    wl = load_watchlist()
    plan: list[dict] = []
    if wl and wl.get("trip_id") == brief["trip_id"]:
        by_name = {c["name"]: c for c in cands}
        for opt in wl.get("options", []):
            c = by_name.get(opt["destination"])
            if c and (opt["depart"], opt["return"]) in valid:
                plan.append(round_trip(brief, c, opt["depart"], opt["return"], "watchlist"))
            if len(plan) >= DAILY_SEARCHES:
                return plan

    # Fill up: ideal dates for each destination, then spread across the grid.
    ideal = ideal_pair(brief, pairs)
    seen = {(p["destination"], p["depart"], p["return"]) for p in plan}
    fillers = [(c, ideal) for c in cands] + [(cands[0], p) for p in spread_sample(pairs, DAILY_SEARCHES)]
    for c, (dep, ret) in fillers:
        if len(plan) >= DAILY_SEARCHES:
            break
        if (c["name"], dep, ret) not in seen:
            plan.append(round_trip(brief, c, dep, ret, "default"))
            seen.add((c["name"], dep, ret))
    return plan


def plan_weekly(brief: dict, today: date | None = None) -> list[dict]:
    today = today or date.today()
    cands = [c for c in brief["destination"]["candidates"] if c.get("airports")]
    pairs = all_date_pairs(brief, today)
    if not cands or not pairs:
        return []
    rotation = today.isocalendar()[1]
    plan: list[dict] = []

    # 1. Date grid, shared across destinations.
    per_dest = max(1, WEEKLY_GRID_SHARE // len(cands))
    for c in cands:
        for dep, ret in spread_sample(pairs, per_dest, rotation):
            plan.append(round_trip(brief, c, dep, ret, "grid"))

    # 2. Two one ways vs round trip, on the ideal dates for the first destination.
    dep, ret = ideal_pair(brief, pairs)
    plan.append(one_way(brief, cands[0], dep, "out", "one_way_check"))
    plan.append(one_way(brief, cands[0], ret, "back", "one_way_check"))

    # 3. Open jaw, when there are two or more destinations.
    if brief["flights"].get("consider_open_jaw") and len(cands) >= 2:
        plan.append(open_jaw(brief, cands[0], cands[1], dep, ret, "open_jaw_check"))
        plan.append(open_jaw(brief, cands[1], cands[0], dep, ret, "open_jaw_check"))

    return plan[:WEEKLY_SEARCHES]


# ==== reading results ====


def _airline_blocked(option: dict, avoid: list[str]) -> bool:
    avoid_l = [a.lower() for a in avoid if a]
    for seg in option.get("flights", []):
        name = (seg.get("airline") or "").lower()
        if any(a in name for a in avoid_l):
            return True
    return False


def _has_red_eye(option: dict) -> bool:
    if any(seg.get("overnight") for seg in option.get("flights", [])):
        return True
    if any(l.get("overnight") for l in option.get("layovers", []) or []):
        return True
    for seg in option.get("flights", []):
        t = (seg.get("departure_airport") or {}).get("time", "")
        hour = int(t[11:13]) if len(t) >= 13 and t[11:13].isdigit() else 12
        if hour >= 23 or hour < 5:
            return True
    return False


def passes_deal_breakers(option: dict, brief: dict) -> tuple[bool, str]:
    f = brief["flights"]
    if option.get("price") is None:
        return False, "no price"
    if _airline_blocked(option, f.get("avoid_airlines", [])):
        return False, "airline to avoid"
    if not f.get("allow_red_eyes") and _has_red_eye(option):
        return False, "red eye"
    stops = max(0, len(option.get("flights", [])) - 1)
    if stops > f.get("max_stops", 9):
        return False, "too many stops"
    max_lay = f.get("max_layover_hours")
    if max_lay and any((l.get("duration") or 0) > max_lay * 60 for l in option.get("layovers", []) or []):
        return False, "layover too long"
    return True, ""


def _fare_notes(option: dict) -> dict:
    texts = list(option.get("extensions", []) or [])
    for seg in option.get("flights", []):
        texts += seg.get("extensions", []) or []
        if seg.get("travel_class"):
            texts.append(seg["travel_class"])
    low = " ".join(texts).lower()
    return {
        "basic_economy": "basic economy" in low or "basic" in low.split(),
        "checked_bag_fee": "checked baggage for a fee" in low or "checked bag for a fee" in low,
        "free_checked_bag": "1 free checked bag" in low or "free checked bag" in low,
        "notes": [t for t in texts if any(w in t.lower() for w in ("bag", "refund", "change", "basic", "seat"))],
    }


def compact_option(option: dict, brief: dict) -> dict:
    segs = option.get("flights", [])
    pax = brief["travelers"]["adults"] + brief["travelers"].get("children", 0)
    price = option.get("price")
    return {
        "price": price,
        "price_per_person": round(price / pax) if price and PRICE_IS_TOTAL_FOR_ALL_PASSENGERS else price,
        "airlines": sorted({s.get("airline") for s in segs if s.get("airline")}),
        "stops": max(0, len(segs) - 1),
        "total_minutes": option.get("total_duration"),
        "from": (segs[0].get("departure_airport") or {}).get("id") if segs else None,
        "to": (segs[-1].get("arrival_airport") or {}).get("id") if segs else None,
        "depart_time": (segs[0].get("departure_airport") or {}).get("time") if segs else None,
        "arrive_time": (segs[-1].get("arrival_airport") or {}).get("time") if segs else None,
        "flight_numbers": [s.get("flight_number") for s in segs],
        "layovers": [{"airport": l.get("id"), "minutes": l.get("duration")} for l in option.get("layovers", []) or []],
        "fare": _fare_notes(option),
        "booking_token": option.get("booking_token"),
        "departure_token": option.get("departure_token"),
    }


def summarize(data: dict, item: dict, brief: dict) -> dict:
    options = (data.get("best_flights") or []) + (data.get("other_flights") or [])
    kept, dropped = [], {}
    for o in options:
        ok, why = passes_deal_breakers(o, brief)
        if ok:
            kept.append(o)
        else:
            dropped[why] = dropped.get(why, 0) + 1
    kept.sort(key=lambda o: o["price"])
    pi = data.get("price_insights") or {}
    pax = brief["travelers"]["adults"] + brief["travelers"].get("children", 0)
    best = kept[0]["price"] if kept else None
    return {
        "checked_at": now_iso(),
        "trip_id": brief["trip_id"],
        "kind": item["kind"],
        "label": item["label"],
        "destination": item["destination"],
        "depart": item["depart"],
        "return": item["return"],
        "origins": item["params"].get("departure_id"),
        "arrivals": item["params"].get("arrival_id"),
        "currency": brief["budget"]["currency"],
        "passengers": pax,
        "price_is_total": PRICE_IS_TOTAL_FOR_ALL_PASSENGERS,
        "lowest_price": best,
        "lowest_price_per_person": (round(best / pax) if best and PRICE_IS_TOTAL_FOR_ALL_PASSENGERS else best),
        "options_found": len(options),
        "options_kept": len(kept),
        "dropped": dropped,
        "google": {
            "lowest_price": pi.get("lowest_price"),
            "price_level": pi.get("price_level"),
            "typical_price_range": pi.get("typical_price_range"),
            "price_history": pi.get("price_history"),
        },
        "top": [compact_option(o, brief) for o in kept[:3]],
        "search_id": (data.get("search_metadata") or {}).get("id"),
    }


# ==== saving ====


def append_log(record: dict) -> Path:
    PRICE_LOG_DIR.mkdir(parents=True, exist_ok=True)
    path = PRICE_LOG_DIR / f"{record['trip_id']}.jsonl"
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
    return path


def update_watchlist(brief: dict, records: list[dict]) -> None:
    """After a weekly scan: the 3 cheapest round trip date options become the daily watchlist."""
    rts = [r for r in records if r["kind"] == "round_trip" and r["lowest_price"]]
    rts.sort(key=lambda r: r["lowest_price"])
    picks, seen = [], set()
    for r in rts:
        key = (r["destination"], r["depart"], r["return"])
        if key not in seen:
            picks.append({"destination": r["destination"], "depart": r["depart"], "return": r["return"],
                          "price": r["lowest_price"]})
            seen.add(key)
        if len(picks) == DAILY_SEARCHES:
            break
    if not picks:
        return
    WATCHLIST_PATH.write_text(json.dumps({
        "trip_id": brief["trip_id"], "updated_at": now_iso(), "options": picks,
    }, indent=2) + "\n", encoding="utf-8")


def write_comparison(brief: dict, records: list[dict]) -> None:
    """Round trip vs two one ways vs open jaw, from this weekly scan."""
    rt = [r for r in records if r["kind"] == "round_trip" and r["lowest_price"]]
    out = next((r for r in records if r["kind"] == "one_way_out"), None)
    back = next((r for r in records if r["kind"] == "one_way_back"), None)
    oj = [r for r in records if r["kind"] == "open_jaw" and r["lowest_price"]]
    result = {
        "trip_id": brief["trip_id"],
        "updated_at": now_iso(),
        "currency": brief["budget"]["currency"],
        "cheapest_round_trip": min(rt, key=lambda r: r["lowest_price"], default=None),
        "two_one_ways": None,
        "open_jaw": min(oj, key=lambda r: r["lowest_price"], default=None),
        "note": "Open jaw prices from Google multi city searches may only cover the first leg. "
                "Treat them as a hint and check before booking.",
    }
    if out and back and out["lowest_price"] and back["lowest_price"]:
        result["two_one_ways"] = {
            "depart": out["depart"], "return": back["return"],
            "total": out["lowest_price"] + back["lowest_price"],
            "out": out["top"][:1], "back": back["top"][:1],
        }
    (SHARED / "flight-comparison.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n",
                                                   encoding="utf-8")


# ==== main ====


def calibrate(brief: dict) -> int:
    """Search one route with everyone, then with 1 adult, and compare the prices."""
    pairs = all_date_pairs(brief)
    cands = [c for c in brief["destination"]["candidates"] if c.get("airports")]
    pax = brief["travelers"]["adults"] + brief["travelers"].get("children", 0)
    if not pairs or not cands:
        print("Need a destination and future dates to calibrate.")
        return 1
    if pax < 2:
        print("Only one traveler, so the price basis doesn't matter.")
        return 0
    dep, ret = ideal_pair(brief, pairs)
    item = round_trip(brief, cands[0], dep, ret, "calibrate")
    q = serpapi.load_quota()
    serpapi.load_env_file()
    serpapi.refresh_account(q)
    try:
        everyone = serpapi.search(item["params"], "flights_calibrate", q, fake_name="round_trip")
        solo_params = {**item["params"], "adults": 1}
        solo_params.pop("children", None)
        one = serpapi.search(solo_params, "flights_calibrate", q, fake_name="round_trip")
    finally:
        serpapi.save_quota(q)

    def cheapest(data):
        opts = (data.get("best_flights") or []) + (data.get("other_flights") or [])
        prices = [o["price"] for o in opts if o.get("price")]
        return min(prices) if prices else None

    p_all, p_one = cheapest(everyone), cheapest(one)
    if not p_all or not p_one:
        print("No prices came back, try again later.")
        return 1
    ratio = p_all / p_one
    is_total = ratio > 1 + (pax - 1) * 0.5  # e.g. 2 people: total if more than 1.5x the solo price
    PRICE_BASIS_PATH.write_text(json.dumps({
        "price_is_total": is_total, "checked_at": now_iso(), "route": f"{item['params']['departure_id']} to "
        f"{item['params']['arrival_id']}, {dep} to {ret}", "price_everyone": p_all, "price_one_adult": p_one,
        "passengers": pax, "ratio": round(ratio, 2),
    }, indent=2) + "\n", encoding="utf-8")
    print(f"Everyone: {p_all}, one adult: {p_one} (ratio {ratio:.2f}). "
          f"Google prices are {'the TOTAL for all passengers' if is_total else 'PER PERSON'}.")
    return 0


def run(mode: str) -> int:
    brief = load_brief()
    if not brief:
        print("No trip brief yet. Run 1-trip-planner/planner.py first.")
        return 1
    problems = validate_brief(brief)
    if problems:
        print("The trip brief has problems:\n  " + "\n  ".join(problems))
        return 1
    if brief["status"] == "done":
        print("This trip is marked done. Nothing to search.")
        return 0

    if mode == "calibrate":
        return calibrate(brief)

    plan = plan_weekly(brief) if mode == "weekly" else plan_daily(brief)
    if not plan:
        print("Nothing to search: no destination airports yet, or all dates are in the past.")
        return 0

    q = serpapi.load_quota()
    if mode == "plan":
        print(f"Daily plan ({len(plan_daily(brief))} searches):")
        for p in plan_daily(brief):
            print(f"  {p['kind']:<12} {p['destination']:<20} {p['depart']} to {p['return']}  ({p['label']})")
        wk = plan_weekly(brief)
        print(f"Weekly plan ({len(wk)} searches):")
        for p in wk:
            print(f"  {p['kind']:<12} {p['destination']:<20} {p['depart'] or ''} {p['return'] or ''}  ({p['label']})")
        print(f"Searches used this month: {serpapi.used_total(q)} of {serpapi.HARD_STOP} (stop)")
        return 0

    serpapi.load_env_file()
    serpapi.refresh_account(q)
    category = f"flights_{mode}"
    left = serpapi.remaining(q, category)
    print(f"{mode.title()} run: {len(plan)} searches planned, {left} left in this month's flight budget.")

    records = []
    for i, item in enumerate(plan):
        try:
            data = serpapi.search(item["params"], category, q, fake_name=f"{item['kind']}")
        except serpapi.BudgetExceeded as e:
            print(f"  Stopping: {e}")
            break
        except serpapi.SerpApiError as e:
            print(f"  Search {i + 1} failed: {e}")
            continue
        rec = summarize(data, item, brief)
        append_log(rec)
        records.append(rec)
        g = rec["google"]
        print(f"  {item['destination']:<22} {item['depart'] or '':<10} {item['return'] or '':<10} "
              f"{rec['lowest_price'] or 'none':>6} {rec['currency']}  google says {g['price_level'] or '?'} "
              f"(typical {g['typical_price_range'] or '?'})")
        serpapi.save_quota(q)

    serpapi.save_quota(q)
    if mode == "weekly" and records:
        update_watchlist(brief, records)
        write_comparison(brief, records)
    print(f"Saved {len(records)} results. Searches used this month: {serpapi.used_total(q)}.")
    return 0 if records or not plan else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Search flights for the active trip")
    parser.add_argument("mode", choices=["daily", "weekly", "plan", "calibrate"])
    args = parser.parse_args(argv)
    return run(args.mode)


if __name__ == "__main__":
    raise SystemExit(main())
