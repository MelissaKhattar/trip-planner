# Trip planner and flight price alerts

A personal system for planning trips together: it writes a shared trip brief, checks flight prices every day, builds our own price history, finds stays within budget, and sends alerts to a Telegram group.

## How it fits together

The modules never talk to each other. Each one only reads and writes files in `shared/`.

```
1-trip-planner/   Questionnaire. Writes shared/trip-brief.json
2-flight-search/  Daily SerpApi Google Flights check. Adds to the price log
3-price-history/  Reads the price log, gives a buy now or wait call
4-stays/          Reads the brief, finds stays within budget
5-overview/       Reads everything, builds the summary, sends Telegram alerts
shared/           trip-brief.json, the price log, and each module's results
common/           Small helpers every module uses to read the brief
```

`shared/trip-brief.json` is the single source of truth. Only one trip is active at a time. Starting a new trip moves the old brief to `shared/archive/`.

## Step 1: make a trip brief

**Easiest: the trip form.** Open https://melissakhattar.github.io/trip-planner/ on your phone or laptop, fill it in, and press **Save to GitHub**. A GitHub page opens with your answers; click **Commit changes**. GitHub then updates the brief, finds destination ideas if you asked, and runs a first flight check.

**Or in a terminal:**

You need Python 3.10 or newer. No extra packages are needed for this step.

```
python 1-trip-planner/planner.py          # answer the questions
python 1-trip-planner/planner.py show     # see the current brief
python 1-trip-planner/planner.py new      # start a brand new trip
```

Run it again any time to change an answer. Your current answers appear in [brackets], so press Enter to keep them.

Prefer not to use the terminal? Ask Claude in the project chat to go through the questions with you and write the brief.

`shared/trip-brief.example.json` shows what a finished brief looks like.

### Not sure where to go?

Leave the destination empty and describe what you're in the mood for ("hot, beach vibes"). The planner then offers to find ideas:

```
python 1-trip-planner/discover.py          # suggest places and pick the ones to track
python 1-trip-planner/discover.py list     # only list ideas
```

It uses Google Travel Explore (1 or 2 searches) for places and rough prices, and last year's weather for your month to check that "hot" really is hot. Limits: Google only filters by beaches, outdoors, museums, history and skiing, and only looks 6 months ahead. For subtler wishes, ask Claude in the project chat.

## Step 2: daily flight search

```
python 2-flight-search/search.py plan      # show what would be searched, spends nothing
python 2-flight-search/search.py daily     # check the best 3 date options
python 2-flight-search/search.py weekly    # wide scan: date grid, one ways, open jaw
```

GitHub runs this automatically every morning (and the weekly scan on Mondays), then saves the results back into the repo:

* `shared/price-log/<trip>.jsonl`: every check, including Google's low/typical/high signal, its typical price range and price history
* `shared/flight-watchlist.json`: the 3 cheapest date options from the last weekly scan, which the daily check follows
* `shared/flight-comparison.json`: round trip vs two one ways vs open jaw
* `shared/quota.json`: searches used this month

You can also start a run by hand: on GitHub open **Actions**, then **Flight search**, then **Run workflow**, and pick a mode.

Flights that break your deal breakers (airlines to avoid, red eyes, too many stops, long layovers) are left out. Bag fees and fare rules are only noted when Google shows them.

## Search budget

SerpApi's free plan gives 250 searches a month. The plan:

| What | When | Searches a month |
| --- | --- | --- |
| Narrow check of the best 3 date options | daily | about 90 |
| Wider scan: date grid, nearby airports, one way pairs, open jaw | weekly | about 80 |
| Google Hotels | weekly | about 12 |
| Buffer for tests and post booking checks | | about 30 |
| Hard stop | | 230 |

## Step 3: Telegram alerts

1. In Telegram, open **@BotFather**, send `/newbot`, pick a name and a username ending in "bot".
2. Save the token it gives you as the GitHub secret `TELEGRAM_BOT_TOKEN`.
3. Add the bot to your group and send `/start` there.
4. On GitHub: **Actions**, **Flight search**, **Run workflow**, mode `telegram-setup`. It finds the group and says hello.

After that, every daily check can send:

* 🎯 a price below your target (per person)
* 📉 a price well below its usual level (Google's verdict at first, your own average after a week)
* ⚠️ prices rising several days in a row, a "buy now" warning
* 💸 after booking, the same trip getting cheaper

The same alert isn't repeated unless the price improves or a week passes.

## Keys and secrets

Keys are never committed. Locally they go in a `.env` file (copy `.env.example`), which git ignores. On GitHub they go in the repository's Actions secrets. To add a key on GitHub: open the repo, then **Settings**, **Secrets and variables**, **Actions**, **New repository secret**. Names used: `SERPAPI_KEY`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`.

## Checks

`python -m unittest discover tests` runs quick checks with saved sample data. No key needed.
