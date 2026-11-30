"""Turn a form submission into the trip brief.

The trip form page saves answers as a new file in shared/inbox/. This
script takes the newest one, checks it, and writes shared/trip-brief.json.
Processed files move to shared/inbox/done/ so nothing is lost.

    python 1-trip-planner/apply_inbox.py

Prints "help_choosing=yes" or "help_choosing=no" on its last line so the
GitHub run knows whether to look for destination ideas.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common.brief import SHARED, empty_brief, load_brief, save_brief, validate_brief  # noqa: E402

INBOX = SHARED / "inbox"
DONE = INBOX / "done"

# Fields the form may set. Anything else in the file is ignored, so a
# submission can never overwrite booking info or internal fields by accident.
FORM_SECTIONS = ["trip_name", "travelers", "origin", "destination", "vibe", "wishes", "dates",
                 "trip_length_nights", "flights", "budget", "constraints", "loyalty", "stays", "alerts"]


def merge(base: dict, incoming: dict) -> dict:
    out = json.loads(json.dumps(base))
    for key in FORM_SECTIONS:
        if key not in incoming:
            continue
        val = incoming[key]
        if isinstance(val, dict) and isinstance(out.get(key), dict):
            for k, v in val.items():
                if k in out[key]:
                    out[key][k] = v
        else:
            out[key] = val
    return out


def normalize(b: dict) -> dict:
    b["origin"]["home_airport"] = (b["origin"].get("home_airport") or "").strip().upper()
    b["origin"]["nearby_airports"] = [a.strip().upper() for a in b["origin"].get("nearby_airports", []) if a.strip()]
    for c in b["destination"].get("candidates", []):
        c["airports"] = [a.strip().upper() for a in c.get("airports", []) if a.strip()]
    b["destination"]["candidates"] = [c for c in b["destination"].get("candidates", []) if c.get("name")]
    bud = b["budget"]
    bud["currency"] = (bud.get("currency") or "EUR").upper()
    bud["total"] = sum(x or 0 for x in (bud.get("flights"), bud.get("stays"), bud.get("spending"))) or None
    return b


def main() -> int:
    files = sorted(p for p in INBOX.glob("*.json")) if INBOX.exists() else []
    if not files:
        # Re-run by hand: keep going with the current brief.
        current = load_brief()
        wants = "yes" if current and current["destination"].get("help_choosing") else "no"
        print("No new form submissions. Using the current trip brief.")
        print(f"help_choosing={wants}")
        _write_outputs(wants)
        return 0

    newest = files[-1]
    incoming = json.loads(newest.read_text(encoding="utf-8"))
    current = load_brief()

    if incoming.get("kind") == "picks":
        return apply_picks(current, incoming, files)
    new_trip = bool(incoming.get("new_trip")) or not current

    from planner import slug  # same folder

    base = empty_brief() if new_trip else current
    brief = normalize(merge(base, incoming))
    d = brief["dates"]
    months = sorted(m for m in (d.get("months") or [d.get("month")]) if m)
    d["months"], d["month"] = months, (months[0] if months else None)
    if not brief["destination"].get("help_choosing"):
        # Suggestions are only kept while you ask for them.
        brief["destination"]["candidates"] = [c for c in brief["destination"]["candidates"] if not c.get("suggested")]
    if new_trip:
        d = brief["dates"]
        when = (d.get("month") or "") if d.get("flexibility") == "month" else (d.get("depart") or "")[:7]
        brief["trip_id"] = slug(f"{when}-{brief.get('trip_name') or 'trip'}")
        brief["status"] = "planning"

    problems = validate_brief(brief)
    if problems:
        print("The form answers have problems, so the trip brief was NOT changed:")
        for p in problems:
            print(f"  {p}")
        return 1

    save_brief(brief)
    DONE.mkdir(parents=True, exist_ok=True)
    for f in files:  # older submissions are superseded by the newest
        f.rename(DONE / f.name)

    print(f"Trip brief updated from {newest.name}: {brief['trip_name']} ({brief['trip_id']})")
    print(f"help_choosing={'yes' if brief['destination'].get('help_choosing') else 'no'}")
    _write_outputs("yes" if brief["destination"].get("help_choosing") else "no")
    return 0


def apply_picks(current: dict | None, incoming: dict, files: list[Path]) -> int:
    """Picks from the Results page: track the chosen ideas, stop tracking the rest."""
    if not current:
        print("No trip brief yet, so there's nothing to add picks to.")
        return 1
    untrack = {n.lower() for n in incoming.get("untrack", [])}
    keep = [c for c in current["destination"]["candidates"]
            if not c.get("suggested") and c["name"].lower() not in untrack]
    names = {c["name"].lower() for c in keep}
    for p in incoming.get("track", []):
        airports = [a.strip().upper() for a in p.get("airports", []) if a.strip()]
        if p.get("name") and airports and p["name"].lower() not in names:
            keep.append({"name": p["name"], "airports": airports, "picked": True})
            names.add(p["name"].lower())
    current["destination"]["candidates"] = keep
    # You chose yourselves, so stop adding automatic suggestions on later saves.
    current["destination"]["help_choosing"] = False
    save_brief(current)
    DONE.mkdir(parents=True, exist_ok=True)
    for f in files:
        f.rename(DONE / f.name)
    print("Now tracking: " + ", ".join(c["name"] for c in keep))
    print("help_choosing=no")
    _write_outputs("no", deep="yes")
    return 0


def _write_outputs(help_choosing: str, deep: str = "no") -> None:
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as f:
            f.write(f"help_choosing={help_choosing}\n")
            f.write(f"deep={deep}\n")


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    raise SystemExit(main())
