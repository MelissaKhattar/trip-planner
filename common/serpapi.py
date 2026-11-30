"""SerpApi client with a monthly search budget.

Every module that spends SerpApi searches goes through `search()`, which
counts searches in shared/quota.json and refuses to go past the budget.

Free plan: 250 successful searches a month. Our limits:
  flights may use up to FLIGHTS_STOP searches in a month,
  everything together stops at HARD_STOP, leaving a buffer below 250.

For tests, set SERPAPI_FAKE_DIR to a folder of saved responses. Then no
network calls are made and nothing is counted against the real quota.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from common.brief import SHARED, now_iso

PLAN_LIMIT = 250
HARD_STOP = 230
FLIGHTS_STOP = 205  # keeps about 25 for stays and manual checks

QUOTA_PATH = SHARED / "quota.json"
SEARCH_URL = "https://serpapi.com/search.json"
ACCOUNT_URL = "https://serpapi.com/account.json"


class BudgetExceeded(Exception):
    """Raised when a search would go past the monthly budget."""


class SerpApiError(Exception):
    pass


def load_env_file(path: Path | None = None) -> None:
    """Read KEY=value lines from .env into the environment, if the file exists."""
    path = path or SHARED.parent / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def _month() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m")


def load_quota(path: Path = QUOTA_PATH) -> dict:
    month = _month()
    if path.exists():
        q = json.loads(path.read_text(encoding="utf-8"))
        if q.get("month") == month:
            return q
    return {"month": month, "used": {}, "account": None, "updated_at": None}


def save_quota(q: dict, path: Path = QUOTA_PATH) -> None:
    q["updated_at"] = now_iso()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(q, indent=2) + "\n", encoding="utf-8")


def used_total(q: dict) -> int:
    return sum(q.get("used", {}).values())


def used_flights(q: dict) -> int:
    return sum(v for k, v in q.get("used", {}).items() if k.startswith("flights"))


def _api_key() -> str:
    key = os.environ.get("SERPAPI_KEY", "").strip()
    if not key:
        raise SerpApiError(
            "SERPAPI_KEY is not set. Put it in the .env file (on your computer) "
            "or in the GitHub repository secrets (for the daily run)."
        )
    return key


def _get_json(url: str, params: dict, timeout: int = 60) -> dict:
    full = url + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(full, headers={"User-Agent": "trip-planner/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")[:300]
        raise SerpApiError(f"SerpApi returned HTTP {e.code}: {body}") from None


def refresh_account(q: dict) -> dict | None:
    """Ask SerpApi how many searches are left. This call is free."""
    if os.environ.get("SERPAPI_FAKE_DIR"):
        return None
    try:
        info = _get_json(ACCOUNT_URL, {"api_key": _api_key()}, timeout=30)
    except (SerpApiError, urllib.error.URLError, TimeoutError) as e:
        print(f"  Could not check SerpApi account usage ({e}). Using our own count.")
        return None
    q["account"] = {
        "checked_at": now_iso(),
        "searches_per_month": info.get("searches_per_month"),
        "this_month_usage": info.get("this_month_usage"),
        "plan_searches_left": info.get("plan_searches_left"),
        "total_searches_left": info.get("total_searches_left"),
    }
    return q["account"]


def remaining(q: dict, category: str) -> int:
    """How many more searches this category may spend this month."""
    total_used = used_total(q)
    acct = q.get("account") or {}
    # Trust SerpApi's own counter if it's higher than ours (e.g. manual tests on the website).
    if isinstance(acct.get("this_month_usage"), int):
        total_used = max(total_used, acct["this_month_usage"])
    left = HARD_STOP - total_used
    if category.startswith("flights"):
        left = min(left, FLIGHTS_STOP - used_flights(q))
    if isinstance(acct.get("plan_searches_left"), int):
        left = min(left, acct["plan_searches_left"] - (PLAN_LIMIT - HARD_STOP))
    return max(0, left)


def search(params: dict, category: str, q: dict, fake_name: str | None = None) -> dict:
    """Run one SerpApi search and count it. Raises BudgetExceeded when out of budget."""
    if remaining(q, category) <= 0:
        raise BudgetExceeded(
            f"Monthly search budget reached ({used_total(q)} used, stop at {HARD_STOP}). "
            "Skipping until next month."
        )

    fake_dir = os.environ.get("SERPAPI_FAKE_DIR")
    if fake_dir:
        name = fake_name or params.get("engine", "response")
        path = Path(fake_dir) / f"{name}.json"
        if not path.exists():
            path = Path(fake_dir) / f"{params.get('engine')}.json"
        data = json.loads(path.read_text(encoding="utf-8"))
    else:
        data = _get_json(SEARCH_URL, {**params, "api_key": _api_key()})

    if data.get("error"):
        # Errors are not counted by SerpApi, so we don't count them either.
        raise SerpApiError(data["error"])

    # Cached repeats are free on SerpApi's side, but we count every successful
    # search to stay on the safe side.
    q.setdefault("used", {})
    q["used"][category] = q["used"].get(category, 0) + 1
    return data
