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

You need Python 3.10 or newer. No extra packages are needed for this step.

```
python 1-trip-planner/planner.py          # answer the questions
python 1-trip-planner/planner.py show     # see the current brief
python 1-trip-planner/planner.py new      # start a brand new trip
```

Run it again any time to change an answer. Your current answers appear in [brackets], so press Enter to keep them.

Prefer not to use the terminal? Ask Claude in the project chat to go through the questions with you and write the brief.

`shared/trip-brief.example.json` shows what a finished brief looks like.

## Search budget

SerpApi's free plan gives 250 searches a month. The plan:

| What | When | Searches a month |
| --- | --- | --- |
| Narrow check of the best 3 date options | daily | about 90 |
| Wider scan: date grid, nearby airports, one way pairs, open jaw | weekly | about 80 |
| Google Hotels | weekly | about 12 |
| Buffer for tests and post booking checks | | about 30 |
| Hard stop | | 230 |

## Keys and secrets

Keys are never committed. Locally they go in a `.env` file (copy `.env.example`), which git ignores. On GitHub they go in the repository's Actions secrets. Setup steps come with the flight search module.
