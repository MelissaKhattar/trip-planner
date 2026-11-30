"""Price alerts to Telegram.

Reads the trip brief and the price log, and sends a short message when:
  1. a price drops below your target (per person),
  2. a price is X% below this route's own average (after a week of history;
     before that, when Google says prices are "low"),
  3. prices have risen several days in a row: "buy now" warning,
  4. after booking: the same trip got cheaper, so you might get a credit.

    python 5-overview/alerts.py          # check and send alerts
    python 5-overview/alerts.py ideas    # send the latest destination ideas
    python 5-overview/alerts.py preview  # print what would be sent, send nothing

The same alert isn't repeated unless the price improves, so the group
doesn't get spammed. That memory lives in shared/alert-state.json.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common import telegram  # noqa: E402
from common.brief import SHARED, load_brief, now_iso  # noqa: E402
from common.serpapi import load_env_file  # noqa: E402

STATE_PATH = SHARED / "alert-state.json"
IDEAS_PATH = SHARED / "destination-ideas.json"
MIN_DAYS_FOR_AVERAGE = 7
REPEAT_AFTER_DAYS = 7  # repeat the same alert after a week even if the price didn't improve
IMPROVE_PCT = 2  # or sooner if it got at least this much cheaper


def load_log(trip_id: str) -> list[dict]:
    path = SHARED / "price-log" / f"{trip_id}.jsonl"
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    return out


def per_person(rec: dict) -> float | None:
    if rec.get("lowest_price_per_person") is not None:
        return rec["lowest_price_per_person"]
    if rec.get("lowest_price") is None:
        return None
    return rec["lowest_price"] / max(1, rec.get("passengers", 1)) if rec.get("price_is_total", True) else rec["lowest_price"]


def daily_lows(records: list[dict]) -> dict[str, dict[str, dict]]:
    """destination -> day -> cheapest round trip record that day."""
    out: dict[str, dict[str, dict]] = {}
    for r in records:
        if r.get("kind") != "round_trip" or r.get("lowest_price") is None:
            continue
        day = r["checked_at"][:10]
        cur = out.setdefault(r["destination"], {}).get(day)
        if cur is None or r["lowest_price"] < cur["lowest_price"]:
            out[r["destination"]][day] = r
    return out


def fmt_dates(rec: dict) -> str:
    def f(d):
        if not d:
            return "?"
        x = datetime.fromisoformat(d)
        return f"{x.day} {x:%b}"
    return f"{f(rec.get('depart'))} to {f(rec.get('return'))}"


def describe(rec: dict) -> str:
    top = (rec.get("top") or [{}])[0]
    stops = top.get("stops")
    stop_txt = "direct" if stops == 0 else (f"{stops} stop{'s' if stops and stops > 1 else ''}" if stops else "")
    mins = top.get("total_minutes")
    time_txt = f"{mins // 60}h{mins % 60:02d}" if mins else ""
    bits = [fmt_dates(rec), ", ".join(top.get("airlines", [])), stop_txt, time_txt,
            f"{top.get('from', '')}→{top.get('to', '')}"]
    return " · ".join(telegram.esc(b) for b in bits if b and b != "→")


def find_alerts(brief: dict, records: list[dict], today: str | None = None) -> list[dict]:
    today = today or date.today().isoformat()
    cur = brief["budget"]["currency"]
    a = brief.get("alerts", {})
    lows = daily_lows(records)
    alerts = []

    for dest, days in lows.items():
        if today not in days:
            continue
        rec = days[today]
        pp = per_person(rec)
        if pp is None:
            continue
        g = rec.get("google") or {}
        history = [per_person(days[d]) for d in sorted(days) if d < today]
        history = [h for h in history if h is not None]

        # 1. Below target
        target = a.get("target_price_per_person")
        if target and pp <= target:
            alerts.append({"type": "below_target", "dest": dest, "price": pp, "rec": rec,
                           "text": f"🎯 <b>{telegram.esc(dest)}: {round(pp)} {cur} per person</b>, below your target of {target}.\n"
                                   f"{describe(rec)}\nTotal for everyone: {rec['lowest_price']} {cur}."})

        # 2. Unusually low
        pct = a.get("below_average_pct") or 15
        if len(history) >= MIN_DAYS_FOR_AVERAGE:
            avg = sum(history) / len(history)
            if pp <= avg * (1 - pct / 100):
                alerts.append({"type": "below_average", "dest": dest, "price": pp, "rec": rec,
                               "text": f"📉 <b>{telegram.esc(dest)}: {round(pp)} {cur} per person</b>, "
                                       f"{round(100 * (1 - pp / avg))}% below its {len(history)} day average of {round(avg)}.\n"
                                       f"{describe(rec)}"})
        elif (g.get("price_level") or "").lower() == "low":
            rng = g.get("typical_price_range")
            rng_txt = f" (usually {rng[0]} to {rng[1]} {cur} total)" if rng else ""
            alerts.append({"type": "google_low", "dest": dest, "price": pp, "rec": rec,
                           "text": f"📉 <b>{telegram.esc(dest)}: Google says prices are LOW</b>, "
                                   f"{round(pp)} {cur} per person{rng_txt}.\n{describe(rec)}\n"
                                   f"<i>Our own history is only {len(history) + 1} day(s) old, so this is Google's view.</i>"})

        # 3. Rising several days in a row
        n = a.get("rising_days") or 3
        series = [per_person(days[d]) for d in sorted(days)][-(n + 1):]
        if len(series) == n + 1 and all(series[i] < series[i + 1] for i in range(n)):
            alerts.append({"type": "rising", "dest": dest, "price": pp, "rec": rec,
                           "text": f"⚠️ <b>{telegram.esc(dest)}: prices up {n} days in a row</b>, "
                                   f"from {round(series[0])} to {round(pp)} {cur} per person. "
                                   f"If these dates work for you, consider booking now.\n{describe(rec)}"})

    # 4. After booking
    b = brief.get("booking") or {}
    if b.get("booked") and b.get("price_paid_total") and b.get("destination"):
        same = [r for r in records if r.get("checked_at", "")[:10] == today and r.get("destination") == b["destination"]
                and r.get("depart") == b.get("depart") and r.get("return") == b.get("return") and r.get("lowest_price")]
        if same:
            now_price = min(r["lowest_price"] for r in same)
            if now_price < b["price_paid_total"]:
                diff = b["price_paid_total"] - now_price
                if b.get("fare_allows_changes"):
                    tip = "Your fare allows changes, so ask the airline for a credit or rebook."
                elif b.get("fare_allows_changes") is False:
                    tip = "Your fare doesn't allow changes, so probably nothing to claim, sadly."
                else:
                    tip = "Check if your fare allows changes; if so, ask for a credit."
                alerts.append({"type": "after_booking", "dest": b["destination"], "price": now_price, "rec": same[0],
                               "text": f"💸 <b>Your booked trip got cheaper</b>: {now_price} {cur} now vs "
                                       f"{b['price_paid_total']} {cur} paid ({diff} less).\n{tip}"})
    return alerts


def should_send(alert: dict, state: dict, today: str) -> bool:
    key = f"{alert['type']}|{alert['dest']}"
    last = state.get(key)
    if not last:
        return True
    if alert["price"] <= last["price"] * (1 - IMPROVE_PCT / 100):
        return True
    return (date.fromisoformat(today) - date.fromisoformat(last["day"])).days >= REPEAT_AFTER_DAYS


def run_alerts(preview: bool = False) -> int:
    brief = load_brief()
    if not brief:
        print("No trip brief yet.")
        return 0
    if brief.get("status") == "done":
        return 0
    records = load_log(brief["trip_id"])
    today = date.today().isoformat()
    alerts = find_alerts(brief, records, today)
    state = json.loads(STATE_PATH.read_text(encoding="utf-8")) if STATE_PATH.exists() else {}
    state = state if state.get("_trip") == brief["trip_id"] else {"_trip": brief["trip_id"]}

    to_send = [a for a in alerts if should_send(a, state, today)]
    if not to_send:
        print(f"No new alerts ({len(alerts)} already sent recently).")
        return 0
    text = "\n\n".join(a["text"] for a in to_send) + f"\n\n<a href=\"{telegram.RESULTS_URL}\">See all prices</a>"
    if preview:
        print(text)
        return 0
    if telegram.send(text):
        for a in to_send:
            state[f"{a['type']}|{a['dest']}"] = {"price": a["price"], "day": today}
        state["_updated"] = now_iso()
        STATE_PATH.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
        print(f"Sent {len(to_send)} alert(s).")
    return 0


def send_ideas(preview: bool = False) -> int:
    brief = load_brief()
    if not brief or not IDEAS_PATH.exists():
        print("No ideas to send.")
        return 0
    ideas = json.loads(IDEAS_PATH.read_text(encoding="utf-8"))
    if ideas.get("trip_id") != brief["trip_id"] or not ideas.get("ideas"):
        print("No ideas for this trip.")
        return 0
    cur = ideas.get("currency", "")
    tracked = {c["name"] for c in brief["destination"]["candidates"]}
    lines = []
    for i in [x for x in ideas["ideas"] if x.get("weather_ok") is not False][:6]:
        w = i.get("weather") or {}
        temp = f", {w['avg_high_c']}°C" if w.get("avg_high_c") is not None else ""
        fm = i.get("flight_minutes")
        temp += f", {fm // 60}h{fm % 60:02d} flight" if fm else ""
        mark = " ✅ tracking" if i["name"] in tracked else ""
        price = f"~{i['flight_price']} {cur}" if i.get("flight_price") else "price ?"
        lines.append(f"• <b>{telegram.esc(i['name'])}</b>, {telegram.esc(i.get('country'))}: {price}{temp}{mark}")
    if not lines:
        print("No ideas matched.")
        return 0
    wish = brief.get("wishes") or ", ".join(brief.get("vibe", [])) or "your trip"
    text = (f"🌍 <b>Ideas for: {telegram.esc(wish)[:120]}</b>\n"
            + "\n".join(lines)
            + f"\n\n<i>Rough Google prices, total for everyone. Exact prices follow in the daily check.</i>\n"
              f"<a href=\"{telegram.RESULTS_URL}\">Results page</a> · <a href=\"{telegram.FORM_URL}\">Change the trip</a>")
    if preview:
        print(text)
        return 0
    telegram.send(text)
    return 0


def send_summary(preview: bool = False) -> int:
    """A short snapshot: current cheapest price per tracked place, plus the best ideas."""
    brief = load_brief()
    if not brief:
        print("No trip brief yet.")
        return 0
    cur = brief["budget"]["currency"]
    lows = daily_lows(load_log(brief["trip_id"]))
    lines = []
    for dest, days in lows.items():
        rec = days[max(days)]
        pp = per_person(rec)
        level = ((rec.get("google") or {}).get("price_level") or "").lower()
        verdict = {"low": "🟢 low", "typical": "🟡 typical", "high": "🔴 high"}.get(level, "")
        lines.append((pp, f"• <b>{telegram.esc(dest)}</b>: {round(pp)} {cur} pp ({rec['lowest_price']} total) "
                          f"{verdict}\n   {describe(rec)}"))
    lines.sort()
    target = (brief.get("alerts") or {}).get("target_price_per_person")
    text = f"✈️ <b>{telegram.esc(brief.get('trip_name') or 'Our trip')}: first look</b>\n\n"
    text += ("<b>Cheapest so far</b>\n" + "\n".join(l for _, l in lines)) if lines else "No flight prices yet."
    text += ("\n\nTarget: " + f"{target} {cur} per person" if target
             else "\n\nNo target price yet. Add one in the form to get alerts.")
    if IDEAS_PATH.exists():
        ideas = json.loads(IDEAS_PATH.read_text(encoding="utf-8"))
        if ideas.get("trip_id") == brief["trip_id"]:
            tracked = {c["name"] for c in brief["destination"]["candidates"]}
            more = [i for i in ideas.get("ideas", []) if i.get("weather_ok") is not False and i["name"] not in tracked][:4]
            if more:
                text += "\n\n<b>Other ideas</b> (rough flight prices, total for everyone)\n" + "\n".join(
                    f"• {telegram.esc(i['name'])}: ~{i.get('flight_price', '?')} {cur}"
                    + (f", {i['weather']['avg_high_c']}°C" if i.get("weather") else "")
                    + (f", {i['flight_minutes'] // 60}h{i['flight_minutes'] % 60:02d} flight" if i.get("flight_minutes") else "") for i in more)
    text += f"\n\n<a href=\"{telegram.RESULTS_URL}\">Results page</a> · <a href=\"{telegram.FORM_URL}\">Trip form</a>"
    if preview:
        print(text)
        return 0
    return 0 if telegram.send(text) else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Send trip alerts to Telegram")
    parser.add_argument("action", nargs="?", default="check", choices=["check", "ideas", "summary", "preview"])
    args = parser.parse_args(argv)
    load_env_file()
    if args.action == "ideas":
        return send_ideas()
    if args.action == "summary":
        return send_summary()
    return run_alerts(preview=args.action == "preview")


if __name__ == "__main__":
    raise SystemExit(main())
