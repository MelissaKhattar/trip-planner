"""Module 1: Trip planner questionnaire.

Asks the questions for the next trip and writes shared/trip-brief.json.
Run it again any time to change answers: your current answers show up as
defaults in [brackets], so you can press Enter to keep them.

    python 1-trip-planner/planner.py          # answer or edit the questions
    python 1-trip-planner/planner.py show     # print the current brief
    python 1-trip-planner/planner.py new      # start a brand new trip
"""

from __future__ import annotations

import argparse
import copy
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common.brief import (  # noqa: E402
    trip_months,
    BRIEF_PATH,
    CABINS,
    IATA_RE,
    VIBES,
    WEATHER_LEVELS,
    empty_brief,
    load_brief,
    save_brief,
    validate_brief,
)

# ==== small input helpers ====


def _show_default(default) -> str:
    if default is None or default == "" or default == []:
        return ""
    if isinstance(default, bool):
        return " [yes]" if default else " [no]"
    if isinstance(default, list):
        return " [" + ", ".join(str(x) for x in default) + "]"
    return f" [{default}]"


def ask(question: str, default=None, required: bool = False) -> str | None:
    while True:
        raw = input(f"{question}{_show_default(default)}: ").strip()
        if raw:
            return raw
        if default not in (None, ""):
            return default
        if not required:
            return None
        print("  Please enter an answer.")


def ask_int(question: str, default=None, minimum: int = 0, required: bool = False) -> int | None:
    while True:
        raw = input(f"{question}{_show_default(default)}: ").strip()
        if not raw:
            if default is not None or not required:
                return default
            print("  Please enter a number.")
            continue
        try:
            value = int(raw.replace(",", "").replace(" ", ""))
        except ValueError:
            print("  Please enter a whole number, like 3.")
            continue
        if value < minimum:
            print(f"  Please enter {minimum} or more.")
            continue
        return value


def ask_yes_no(question: str, default: bool) -> bool:
    while True:
        raw = input(f"{question}{_show_default(default)} (yes/no): ").strip().lower()
        if not raw:
            return default
        if raw in ("y", "yes", "ja", "j"):
            return True
        if raw in ("n", "no", "nee"):
            return False
        print("  Please answer yes or no.")


def ask_list(question: str, default: list | None = None) -> list[str]:
    raw = input(f"{question} (separate with commas){_show_default(default)}: ").strip()
    if not raw:
        return list(default or [])
    if raw.lower() in ("none", "-", "nothing"):
        return []
    return [x.strip() for x in raw.split(",") if x.strip()]


def ask_airports(question: str, default: list | None = None, required: bool = False) -> list[str]:
    while True:
        codes = [c.upper() for c in ask_list(question, default)]
        bad = [c for c in codes if not IATA_RE.match(c)]
        if bad:
            print(f"  These are not 3 letter airport codes: {', '.join(bad)}. Example: AMS, EIN")
            continue
        if required and not codes:
            print("  Please enter at least one airport code.")
            continue
        return codes


def ask_choice(question: str, options: list[str], default: str | None) -> str:
    labels = ", ".join(options)
    while True:
        raw = input(f"{question} ({labels}){_show_default(default)}: ").strip().lower().replace(" ", "_")
        if not raw and default:
            return default
        if raw in options:
            return raw
        # allow numbers or first letters
        if raw.isdigit() and 1 <= int(raw) <= len(options):
            return options[int(raw) - 1]
        matches = [o for o in options if o.startswith(raw)] if raw else []
        if len(matches) == 1:
            return matches[0]
        print(f"  Please pick one of: {labels}")


def ask_date(question: str, default: str | None) -> str:
    while True:
        raw = ask(question + " (YYYY-MM-DD)", default, required=True)
        if re.match(r"^\d{4}-\d{2}-\d{2}$", raw or ""):
            return raw
        print("  Please write the date like 2027-05-14.")


def section(title: str) -> None:
    print(f"\n=== {title} ===")


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "trip"


# ==== the questionnaire ====


def run_questions(b: dict) -> dict:
    b = copy.deepcopy(b)

    section("Who is going")
    b["travelers"]["adults"] = ask_int("Adults", b["travelers"]["adults"], minimum=1)
    b["travelers"]["children"] = ask_int("Children", b["travelers"]["children"], minimum=0)

    section("Airports")
    print("Use 3 letter airport codes. Amsterdam is AMS, Eindhoven is EIN, Brussels is BRU.")
    home = ask_airports("Home airport", [b["origin"]["home_airport"]] if b["origin"]["home_airport"] else None, required=True)
    b["origin"]["home_airport"] = home[0]
    b["origin"]["nearby_airports"] = [
        a for a in ask_airports("Other airports you'd drive or take the train to", b["origin"]["nearby_airports"])
        if a != home[0]
    ]

    section("Vibe")
    print("Ideas: " + ", ".join(VIBES) + " (or write your own)")
    b["vibe"] = [v.lower() for v in ask_list("What kind of trip is this", b["vibe"])]
    b["wishes"] = ask(
        "In your own words, what are you in the mood for? (for example: hot, beach, great seafood)",
        b.get("wishes"),
    ) or ""

    section("Dates")
    d = b["dates"]
    print("exact = fixed dates, plus_minus = a few days either side, month = any time in one or more months")
    d["flexibility"] = ask_choice("How flexible are your dates", ["exact", "plus_minus", "month"], d["flexibility"])
    if d["flexibility"] == "month":
        while True:
            ms = ask_list("Which months (YYYY-MM)", trip_months(b))
            if ms and all(re.match(r"^\d{4}-\d{2}$", m) for m in ms):
                d["months"] = sorted(dict.fromkeys(ms))
                d["month"] = d["months"][0]
                break
            print("  Please write months like 2027-05, 2027-06.")
    else:
        d["depart"] = ask_date("Ideal departure date", d["depart"])
        d["return"] = ask_date("Ideal return date", d["return"])
        if d["flexibility"] == "plus_minus":
            d["plus_minus_days"] = ask_int("How many days either side is OK", d["plus_minus_days"], minimum=1)

    n = b["trip_length_nights"]
    n["min"] = ask_int("Shortest trip, in nights", n["min"], minimum=1)
    n["max"] = ask_int("Longest trip, in nights", max(n["max"], n["min"]), minimum=n["min"])

    section("Destination")
    current = [c["name"] for c in b["destination"]["candidates"]]
    names = ask_list("Destination ideas, cities or countries (or leave empty for help)", current)
    candidates = []
    old = {c["name"]: c for c in b["destination"]["candidates"]}
    for name in names:
        prev = old.get(name, {}).get("airports")
        airports = ask_airports(f"  Airport codes for {name}", prev)
        candidates.append({"name": name, "airports": airports})
    b["destination"]["candidates"] = candidates
    b["destination"]["help_choosing"] = ask_yes_no(
        "Do you want ideas that match your wishes", b["destination"]["help_choosing"] or not candidates
    )


    section("Flights")
    f = b["flights"]
    f["cabin"] = ask_choice("Cabin class", CABINS, f["cabin"])
    f["checked_bags"] = ask_int("Checked bags per person", f["checked_bags"], minimum=0)
    f["max_stops"] = ask_int("Most stops you'll accept each way (0 = direct only)", f["max_stops"], minimum=0)
    f["max_layover_hours"] = ask_int("Longest layover you'll accept, in hours", f["max_layover_hours"], minimum=1)
    f["allow_red_eyes"] = ask_yes_no("Are overnight (red eye) flights OK", f["allow_red_eyes"])
    f["avoid_airlines"] = ask_list("Airlines to avoid", f["avoid_airlines"])
    f["consider_open_jaw"] = ask_yes_no(
        "Consider flying into one city and home from another", f["consider_open_jaw"]
    )

    section("Budget")
    bud = b["budget"]
    bud["currency"] = (ask("Currency (EUR, USD, GBP...)", bud["currency"], required=True) or "EUR").upper()
    bud["flights"] = ask_int("Flight budget, total for everyone", bud["flights"], minimum=0)
    bud["stays"] = ask_int("Stay budget, total for the whole trip", bud["stays"], minimum=0)
    bud["spending"] = ask_int("Spending money (food, activities, local transport)", bud["spending"], minimum=0)
    bud["total"] = sum(x or 0 for x in (bud["flights"], bud["stays"], bud["spending"])) or None
    if bud["total"]:
        print(f"  Total trip budget: {bud['total']} {bud['currency']}")

    section("Price alerts")
    a = b["alerts"]
    a["target_price_per_person"] = ask_int(
        f"Alert me when a round trip drops below this price per person ({bud['currency']})",
        a["target_price_per_person"],
        minimum=0,
    )
    a["below_average_pct"] = ask_int("Also alert when it's this % below its usual price", a["below_average_pct"], minimum=1)
    a["rising_days"] = ask_int("Warn 'buy now' after prices rise this many days in a row", a["rising_days"], minimum=2)

    section("Passports, visas and weather")
    c = b["constraints"]
    c["passports"] = ask_list("Passports you hold (countries)", c["passports"])
    c["visa_notes"] = ask("Any visa limits or places you can't go", c["visa_notes"]) or ""
    c["weather_importance"] = ask_choice("How much does weather matter", WEATHER_LEVELS, c["weather_importance"])
    c["weather_notes"] = ask("Weather wishes (for example: warm, no rainy season)", c["weather_notes"]) or ""

    section("Points and perks")
    lo = b["loyalty"]
    lo["programs"] = ask_list("Airline or hotel loyalty programs", lo["programs"])
    lo["points_notes"] = ask("Points or miles you could use", lo["points_notes"]) or ""
    lo["card_perks"] = ask("Credit card travel perks (free bags, lounge, insurance)", lo["card_perks"]) or ""

    section("Where to stay")
    s = b["stays"]
    s["neighborhoods"] = ask_list("Neighborhoods or areas you'd like", s["neighborhoods"])
    s["help_picking"] = ask_yes_no("Do you want help picking an area", s["help_picking"] or not s["neighborhoods"])
    s["near"] = ask_list("Places you want to be close to (beach, old town, a restaurant)", s["near"])
    want_rentals = ask_yes_no("Include apartments and Airbnb style rentals, not just hotels", "rental" in s["types"])
    s["types"] = ["hotel", "rental"] if want_rentals else ["hotel"]
    s["prefer_free_cancellation"] = ask_yes_no("Prefer free cancellation", s["prefer_free_cancellation"])

    section("Name this trip")
    default_name = b.get("trip_name") or (", ".join(c["name"] for c in candidates) or "Next trip")
    b["trip_name"] = ask("Short name for this trip", default_name, required=True)
    if not b.get("trip_id"):
        when = trip_months(b)[0] if d["flexibility"] == "month" else (d["depart"] or "")[:7]
        b["trip_id"] = slug(f"{when}-{b['trip_name']}")

    return b


def summary(b: dict) -> str:
    d = b["dates"]
    if d["flexibility"] == "month":
        when = f"any time in {', '.join(trip_months(b))}"
    elif d["flexibility"] == "exact":
        when = f"{d['depart']} to {d['return']} (exact)"
    else:
        when = f"{d['depart']} to {d['return']}, give or take {d['plus_minus_days']} days"
    dest = ", ".join(f"{c['name']} ({'/'.join(c['airports']) or '?'})" for c in b["destination"]["candidates"]) or "not chosen yet"
    bud = b["budget"]
    lines = [
        f"Trip:         {b['trip_name']}  (id: {b['trip_id']})",
        f"Travelers:    {b['travelers']['adults']} adults, {b['travelers']['children']} children",
        f"From:         {', '.join([b['origin']['home_airport']] + b['origin']['nearby_airports'])}",
        f"To:           {dest}" + ("  + wants ideas" if b["destination"]["help_choosing"] else ""),
        f"Vibe:         {', '.join(b['vibe']) or 'not set'}",
        f"When:         {when}, {b['trip_length_nights']['min']} to {b['trip_length_nights']['max']} nights",
        f"Flights:      {b['flights']['cabin']}, {b['flights']['checked_bags']} checked bag(s) each, "
        f"max {b['flights']['max_stops']} stop(s), layover up to {b['flights']['max_layover_hours']}h, "
        f"red eyes {'OK' if b['flights']['allow_red_eyes'] else 'no'}",
        f"Budget:       flights {bud['flights']}, stays {bud['stays']}, spending {bud['spending']} "
        f"= {bud['total']} {bud['currency']}",
        f"Alert target: {b['alerts']['target_price_per_person']} {bud['currency']} per person",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Plan the next trip and write shared/trip-brief.json")
    parser.add_argument(
        "action",
        nargs="?",
        default="edit",
        choices=["edit", "show", "new"],
        help="edit (default) answers the questions, show prints the brief, new starts a new trip",
    )
    args = parser.parse_args(argv)
    args.show = args.action == "show"
    args.new = args.action == "new"

    current = load_brief()

    if args.show:
        if not current:
            print("No trip brief yet. Run this script without 'show' to make one.")
            return 1
        print(summary(current))
        problems = validate_brief(current)
        if problems:
            print("\nThings to fix:\n  " + "\n  ".join(problems))
        return 0

    if current and not args.new:
        print(f"Editing your current trip: {current.get('trip_name')}. Press Enter to keep an answer.")
        base = current
    else:
        base = empty_brief()
        if current:
            print(f"Starting a new trip. '{current.get('trip_name')}' will be archived when you save.")

    try:
        brief = run_questions(base)
    except (KeyboardInterrupt, EOFError):
        print("\nStopped. Nothing was saved.")
        return 1

    if args.new or not current:
        brief["status"] = "planning"
        brief["booking"] = empty_brief()["booking"]

    print("\n" + summary(brief))
    problems = validate_brief(brief)
    if problems:
        print("\nThese answers need fixing before I can save:\n  " + "\n  ".join(problems))
        print("Run the script again; your answers so far were not saved.")
        return 1

    if not ask_yes_no("\nSave this trip brief", True):
        print("Not saved.")
        return 1

    save_brief(brief)
    print(f"Saved to {BRIEF_PATH.relative_to(BRIEF_PATH.parent.parent)}")

    if brief["destination"]["help_choosing"] and ask_yes_no(
        "\nLook for destination ideas now? This uses 1 or 2 of this month's searches", True
    ):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import discover  # noqa: E402

        return discover.main(["pick"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
