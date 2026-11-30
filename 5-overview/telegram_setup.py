"""Find our Telegram group's chat id and say hello.

Steps before running: create the bot with BotFather, save its token as the
TELEGRAM_BOT_TOKEN secret, add the bot to your group, send /start there.

    python 5-overview/telegram_setup.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common import telegram  # noqa: E402
from common.brief import now_iso  # noqa: E402
from common.serpapi import load_env_file  # noqa: E402


def main() -> int:
    load_env_file()
    try:
        res = telegram.api("getUpdates", {"allowed_updates": json.dumps(["message", "my_chat_member"])})
        me = telegram.api("getMe")
    except RuntimeError as e:
        print(f"Problem: {e}")
        return 1
    bot_name = me.get("result", {}).get("username", "your bot")

    chats = {}
    for u in res.get("result", []):
        msg = u.get("message") or u.get("my_chat_member") or {}
        chat = msg.get("chat")
        if chat:
            chats[chat["id"]] = chat
    groups = [c for c in chats.values() if c.get("type") in ("group", "supergroup")]
    pick = (groups or list(chats.values()) or [None])[-1]
    if not pick:
        print(f"No chats found. Add @{bot_name} to your group and send /start in it, then run this again.")
        return 1
    if len(groups) > 1:
        print("Found several groups: " + ", ".join(f"{g.get('title')} ({g['id']})" for g in groups)
              + f". Using the most recent one: {pick.get('title')}.")

    telegram.CONFIG_PATH.write_text(json.dumps({
        "chat_id": pick["id"], "title": pick.get("title") or pick.get("first_name"),
        "type": pick.get("type"), "bot": bot_name, "saved_at": now_iso(),
    }, indent=2) + "\n", encoding="utf-8")
    print(f"Saved chat: {pick.get('title') or pick.get('first_name')} ({pick.get('type')})")

    ok = telegram.send(
        "👋 <b>Hi, I'm your trip bot.</b>\n"
        "I'll post here when flight prices drop below your target, are unusually low, "
        "or keep rising (time to book).\n\n"
        f"Change the trip: <a href=\"{telegram.FORM_URL}\">trip form</a>\n"
        f"See everything: <a href=\"{telegram.RESULTS_URL}\">results page</a>"
    )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
