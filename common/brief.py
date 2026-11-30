"""Shared helpers for reading and writing the trip brief.

Every module reads shared/trip-brief.json through these helpers, so the
format lives in one place. Modules never import each other, only this.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SHARED = ROOT / "shared"
BRIEF_PATH = SHARED / "trip-brief.json"
ARCHIVE_DIR = SHARED / "archive"

SCHEMA_VERSION = 1

VIBES = ["beach", "city", "food", "adventure", "relaxing", "nature", "culture", "nightlife", "ski"]
CABINS = ["economy", "premium_economy", "business", "first"]
FLEX_MODES = ["exact", "plus_minus", "month"]
WEATHER_LEVELS = ["low", "medium", "high"]
STATUSES = ["planning", "booked", "done"]

IATA_RE = re.compile(r"^[A-Z]{3}$")


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def empty_brief() -> dict:
    """The full shape of a brief, with nothing filled in."""
    return {
        "schema_version": SCHEMA_VERSION,
        "trip_id": None,
        "trip_name": None,
        "status": "planning",
        "created_at": None,
        "updated_at": None,
        "travelers": {"adults": 2, "children": 0},
        "origin": {"home_airport": None, "nearby_airports": []},
        "destination": {
            "candidates": [],  # list of {"name": str, "airports": [IATA]}
            "help_choosing": False,
        },
        "vibe": [],
        "wishes": "",  # free text, e.g. "hot, beach vibes, good seafood"
        "dates": {
            "flexibility": "plus_minus",
            "depart": None,       # YYYY-MM-DD, used for exact and plus_minus
            "return": None,       # YYYY-MM-DD, used for exact and plus_minus
            "plus_minus_days": 3,
            "month": None,        # first of "months", kept for older files
            "months": [],         # YYYY-MM list, used for month mode (one or more months)
        },
        "trip_length_nights": {"min": 7, "max": 10},
        "flights": {
            "cabin": "economy",
            "checked_bags": 1,
            "max_stops": 1,
            "max_layover_hours": 4,
            "allow_red_eyes": False,
            "avoid_airlines": [],
            "consider_open_jaw": True,
        },
        "budget": {
            "currency": "EUR",
            "flights": None,
            "stays": None,
            "spending": None,
            "total": None,
        },
        "constraints": {
            "passports": [],
            "visa_notes": "",
            "weather_importance": "medium",
            "weather_notes": "",
        },
        "loyalty": {"programs": [], "points_notes": "", "card_perks": ""},
        "stays": {
            "neighborhoods": [],
            "help_picking": False,
            "near": [],
            "types": ["hotel", "rental"],
            "prefer_free_cancellation": True,
        },
        "alerts": {
            "target_price_per_person": None,
            "below_average_pct": 15,
            "rising_days": 3,
        },
        "booking": {
            "booked": False,
            "destination": None,  # name as in destination candidates
            "depart": None,
            "return": None,
            "price_paid_total": None,
            "fare_allows_changes": None,
            "booked_on": None,
            "notes": "",
        },
    }


def load_brief(path: Path = BRIEF_PATH) -> dict | None:
    if not path.exists():
        return None
    with path.open(encoding="utf-8") as f:
        return json.load(f)


def save_brief(brief: dict, path: Path = BRIEF_PATH) -> None:
    """Validate, stamp and write the brief. Archives the old one if the trip changed."""
    problems = validate_brief(brief)
    if problems:
        raise ValueError("Trip brief is not valid:\n  " + "\n  ".join(problems))

    old = load_brief(path)
    if old and old.get("trip_id") and old.get("trip_id") != brief.get("trip_id"):
        ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
        archived = ARCHIVE_DIR / f"trip-brief-{old['trip_id']}.json"
        archived.write_text(json.dumps(old, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    brief["updated_at"] = now_iso()
    brief.setdefault("created_at", brief["updated_at"])
    if not brief["created_at"]:
        brief["created_at"] = brief["updated_at"]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(brief, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _parse_date(value: str | None) -> date | None:
    if not value:
        return None
    return date.fromisoformat(value)


def validate_brief(b: dict) -> list[str]:
    """Return a list of problems. Empty list means the brief is usable."""
    p: list[str] = []

    if not b.get("trip_id"):
        p.append("trip_id is missing")
    if b.get("status") not in STATUSES:
        p.append(f"status must be one of {STATUSES}")

    home = b["origin"].get("home_airport")
    if not home or not IATA_RE.match(home):
        p.append("home airport must be a 3 letter code like AMS")
    for code in b["origin"].get("nearby_airports", []):
        if not IATA_RE.match(code):
            p.append(f"nearby airport '{code}' is not a 3 letter code")

    cands = b["destination"].get("candidates", [])
    if not cands and not b["destination"].get("help_choosing"):
        p.append("add at least one destination, or ask for help choosing")
    for c in cands:
        for code in c.get("airports", []):
            if not IATA_RE.match(code):
                p.append(f"destination airport '{code}' is not a 3 letter code")

    d = b["dates"]
    if d.get("flexibility") not in FLEX_MODES:
        p.append(f"date flexibility must be one of {FLEX_MODES}")
    elif d["flexibility"] == "month":
        months = trip_months(b)
        if not months:
            p.append("pick at least one month")
        for m in months:
            if not re.match(r"^\d{4}-\d{2}$", m):
                p.append(f"month '{m}' must look like 2027-05")
    else:
        try:
            dep, ret = _parse_date(d.get("depart")), _parse_date(d.get("return"))
        except ValueError:
            p.append("dates must look like 2027-05-14")
        else:
            if not dep or not ret:
                p.append("depart and return dates are needed")
            elif ret <= dep:
                p.append("return date must be after depart date")

    n = b["trip_length_nights"]
    if not (1 <= n.get("min", 0) <= n.get("max", 0)):
        p.append("trip length: min nights must be at least 1 and not more than max")

    t = b["travelers"]
    if t.get("adults", 0) < 1:
        p.append("at least one adult traveler is needed")

    if b["flights"].get("cabin") not in CABINS:
        p.append(f"cabin must be one of {CABINS}")

    if b["constraints"].get("weather_importance") not in WEATHER_LEVELS:
        p.append(f"weather importance must be one of {WEATHER_LEVELS}")

    return p


def trip_months(b: dict) -> list[str]:
    """The months to search in month mode, oldest first. Works with old briefs that have one 'month'."""
    d = b.get("dates", {})
    months = list(d.get("months") or [])
    if not months and d.get("month"):
        months = [d["month"]]
    return sorted(dict.fromkeys(m for m in months if m))


def all_destination_airports(b: dict) -> list[str]:
    out: list[str] = []
    for c in b["destination"].get("candidates", []):
        for code in c.get("airports", []):
            if code not in out:
                out.append(code)
    return out


def all_origin_airports(b: dict) -> list[str]:
    home = b["origin"]["home_airport"]
    return [home] + [a for a in b["origin"].get("nearby_airports", []) if a != home]
