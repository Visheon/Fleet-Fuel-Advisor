# Fleet Fuel Advisor

Tells UK businesses with vans or cars when and where to buy fuel, and proves how much it saves. It forecasts pump prices for the next 7 days, gives fill-up advice, flags stations that are slow to pass on price drops, and writes a weekly briefing. A fine-tuned open-weight model (Qwen3.5-4B + LoRA) reads oil and energy news and predicts whether UK pump prices go up, down or flat next week.

Built by Brandon and Dom, second-year Computer Science & AI students at Loughborough.

**Status:** Stage 1, setup. See [PROGRESS.md](PROGRESS.md) for who is doing what.

## Docs

- [Project plan](docs/project-plan.md): success criteria, data, stages, costs
- [Data sources check](docs/data-sources-check.md): licences, limits and data volumes
- [Research notes](docs/research/)

## Daily price collector

Fuel Finder only publishes today's prices, so we save a full snapshot every day.

- Code: `collector/fuel_finder_snapshot.py` (tests in `tests/`).
- Schedule: a Google Cloud Run job in London (europe-west2), started by Cloud Scheduler, will run it and load the data into BigQuery. It can't run on GitHub Actions: Fuel Finder's firewall blocks GitHub's servers (tested 5 Dec 2026), while a London Cloud Run job gets through. The raw data stays private because the Fuel Finder API terms say not to redistribute it.
- Run it on your own computer: `python collector/fuel_finder_snapshot.py --max-batches 1` (keys come from `.env`).

## Stack

Python, Google BigQuery + dbt, GitHub Actions, Kaggle + Unsloth, Ollama, FastAPI on Render, Next.js + TypeScript on Vercel, Playwright.

## Data sources and licences

Fuel Finder (GOV.UK, OGL), DESNZ weekly road fuel prices (OGL v3), US EIA Brent prices (public domain, source: U.S. Energy Information Administration), ECB reference exchange rates (source: ECB), GDELT (gdeltproject.org).
