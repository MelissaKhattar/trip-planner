"""Send messages to our Telegram group.

Needs TELEGRAM_BOT_TOKEN (GitHub secret or .env). The group's chat id is
found once by 5-overview/telegram_setup.py and saved in shared/telegram.json
(a chat id is useless without the token, so it is fine to keep in the repo).
TELEGRAM_CHAT_ID in the environment overrides the saved one.

If Telegram isn't set up yet, sending just prints the message instead.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request

from common.brief import SHARED

CONFIG_PATH = SHARED / "telegram.json"
RESULTS_URL = "https://melissakhattar.github.io/trip-planner/docs/results.html"
FORM_URL = "https://melissakhattar.github.io/trip-planner/docs/"


def _token() -> str | None:
    return os.environ.get("TELEGRAM_BOT_TOKEN", "").strip() or None


def chat_id() -> str | None:
    env = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if env:
        return env
    if CONFIG_PATH.exists():
        return str(json.loads(CONFIG_PATH.read_text(encoding="utf-8")).get("chat_id") or "") or None
    return None


def api(method: str, params: dict | None = None) -> dict:
    token = _token()
    if not token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN is not set")
    url = f"https://api.telegram.org/bot{token}/{method}"
    data = urllib.parse.urlencode(params or {}).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"User-Agent": "trip-planner/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")[:300]
        # Never print the URL: it contains the token.
        raise RuntimeError(f"Telegram said HTTP {e.code}: {body}") from None


def send(text: str) -> bool:
    """Send an HTML formatted message. Returns True if it went out."""
    cid = chat_id()
    if not _token() or not cid:
        print("Telegram is not set up yet, so here is the message instead:\n" + text)
        return False
    try:
        res = api("sendMessage", {"chat_id": cid, "text": text, "parse_mode": "HTML",
                                  "disable_web_page_preview": "true"})
    except (RuntimeError, urllib.error.URLError, TimeoutError) as e:
        print(f"Could not send to Telegram: {e}\nMessage was:\n{text}")
        return False
    if not res.get("ok"):
        print(f"Telegram refused the message: {res.get('description')}")
        return False
    return True


def esc(s) -> str:
    return str(s if s is not None else "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
