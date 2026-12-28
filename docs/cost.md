# Cost

Only calls to the model vendor cost money. Embedding runs on your computer.

## What calls a model

| when | model | volume |
|---|---|---|
| daily screening: one reason per posting that passes the filters | small (Haiku) | many, small |
| "prepare application": parse, assess, draft, judge | main (Sonnet) and judge | 15 to 22 calls in the measured runs |

## Measured (2026-12-15, demo data, real API)

One prepared resume with the default models: **about US$0.17 to 0.34**. With Opus as the main model
(two runs only): US$0.38 and 0.53, a little over twice as much on the same two postings. Screening
was not measured separately. Details and limits:
[progress.md, P5b](../specs/portfolio-fork-ready/progress.md).

Prices and model behaviour change; treat these as an order of magnitude.

## Limits

- `JOBAGENT_DAILY_LLM_BUDGET_USD` (default 3): a preparation does not start if today's spend plus
  its worst-case estimate (about US$0.41 with the defaults, about 1.11 with Opus) would pass it.
- `JOBAGENT_PREPARE_CONFIRM_AFTER` (default 3): later preparations on the same day ask first.
- Screening spend counts toward the day but is not stopped by these limits, and the CLI
  `jobagent resume generate` does not check them.
- Every call is recorded; the web page shows today's spend. `JOBAGENT_PRICE_OVERRIDES` updates the
  built-in prices.
- Set a spending limit in your vendor console too: these checks live in this program.
