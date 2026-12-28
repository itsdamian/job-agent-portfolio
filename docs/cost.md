# Cost

Only calls to the model vendor cost money. Embedding runs on your computer.

## What calls a model

| when | model | volume |
|---|---|---|
| daily screening: one reason per posting that passes the filters | small (Haiku) | many, small |
| "prepare application": parse, assess, draft, judge | main (Sonnet) and judge | 11 to 26 calls in the measured runs |

## Measured (2026-12-28, demo data, real API)

Five invented job descriptions, each prepared once per main model, the same judge (Haiku):

| main model | approved | cost per preparation | calls |
|---|---|---|---|
| Sonnet (default) | 4 of 5 | US$0.10 to 0.28, mean 0.16 | 11 to 26 |
| Opus | 3 of 5 | US$0.23 to 0.69, mean 0.41 | 10 to 25 |

A failed preparation costs money too. Screening was not measured separately. Details:
[progress.md](../specs/portfolio-fork-ready/progress.md).

Prices and model behaviour change; treat these as an order of magnitude.

## Limits

- `JOBAGENT_DAILY_LLM_BUDGET_USD` (default 3): a preparation does not start if today's spend plus
  its worst-case estimate (about US$0.41 with the defaults; about 0.80 with Opus and a Haiku judge, 1.11
  with a Sonnet judge) would pass it.
- `JOBAGENT_PREPARE_CONFIRM_AFTER` (default 3): later preparations on the same day ask first.
- Screening spend counts toward the day but is not stopped by these limits, and the CLI
  `jobagent resume generate` does not check them.
- Every call is recorded; the web page shows today's spend. `JOBAGENT_PRICE_OVERRIDES` updates the
  built-in prices.
- Set a spending limit in your vendor console too: these checks live in this program.
