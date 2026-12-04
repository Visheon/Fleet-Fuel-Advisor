# Fleet fuel advisor: project plan

Dec 4, 2026 · Mr Richardson

## The pitch

We're building a tool that tells businesses with vans or cars when and where to buy fuel, and proves how much money it saves. It forecasts petrol and diesel prices at UK forecourts for the next 7 days, picks the cheapest place and time to fill up on each driver's route, flags stations that are slow to pass on price drops, and writes a short weekly briefing. Inside it is our own fine-tuned open-weight model, which reads oil and energy news and predicts whether pump prices will rise, fall or stay flat next week. We'll test it against what prices actually did.

## Success criteria

We fix these before building and only change them with a written reason. Every model is scored on a held-out period it never saw during training.

| What we measure | Baseline to beat | Target |
| --- | --- | --- |
| 7-day pump price forecast error (pence per litre, average) | "Price stays the same as today" | At least 15% lower error than the baseline |
| News model: up, down or flat next week (% correct) | Always guessing the most common answer, plus the untrained open-weight model | At least 10 points better than the untrained model, and within 5 points of Claude |
| Fill-up advice savings (simulated on past data) | Filling up at the nearest station whenever the tank is low | At least 2p per litre saved on average |
| Cost per weekly briefing | n/a | Under 1p (our own model runs free) |
| Data pipeline health | n/a | The Fuel Finder change-only pull runs every 3 hours and the full snapshot once a day. EIA, ECB and the weekly DESNZ prices land on schedule. Automatic checks fail loudly on a missed run or a day with no new rows |
| Staying inside free tiers | n/a | All our BigQuery tables stay under 2 GB a year (cap 10 GB). Every GDELT query is dry-run with a bytes-billed cap, and total scans stay under 1 TB a month. Spend stays at £0 apart from the Claude Haiku comparison |
| Data licences | n/a | Every source is openly licensed or public domain, cited in the app and README, and API use follows Fuel Finder's fair use policy |

The test set is a fixed block of weeks at the end of the data, chosen before training. It includes at least one big price swing so the test isn't too easy.

## Data sources

The most important finding is that Fuel Finder only gives today's prices, not a history. That means we have to start our own daily collector in week 1, because every day we don't collect is lost for good. Long-term history comes from the weekly national averages instead.

| Source | What it gives | How often | Access | Checked? |
| --- | --- | --- | --- | --- |
| [Fuel Finder (GOV.UK)](https://www.gov.uk/guidance/access-the-latest-fuel-prices-and-forecourt-data-via-api-or-email) | Current price of every fuel at every UK forecourt (about 7,500 stations), plus address, brand, opening hours and update times | Stations must publish within 30 minutes of a change. The CSV download refreshes twice a day | Free under the Open Government Licence, plus a fair use policy for API users. API needs a GOV.UK One Login and OAuth client credentials; the CSV needs no sign-up | Yes |
| [UK government weekly road fuel prices](https://www.gov.uk/government/statistics/weekly-road-fuel-prices) (DESNZ) | National average petrol and diesel price each week, back to 2003 | Weekly | Free CSV download, no key, Open Government Licence v3 | Yes |
| [Brent crude oil price (US EIA)](https://www.eia.gov/opendata/faqs.php) | Daily Brent spot price in dollars | Daily | Free API key. Stay under about 9,000 requests an hour. Public domain, cite the EIA. Not FRED, whose terms ban use in training machine learning systems | Yes |
| [Pound-to-dollar exchange rate (ECB)](https://data.ecb.europa.eu/help/api/data) | Daily USD and GBP reference rates against the euro; GBP/USD = USD per EUR ÷ GBP per EUR | Daily, about 16:00 CET | Free, no key. Reuse allowed with the ECB cited. Not the Bank of England, whose spot rates are third-party licensed and excluded from its open licence | Yes |
| [GDELT news (in BigQuery)](https://www.gdeltproject.org/data.html) | World news headlines and themes, filterable to oil and energy | Every 15 minutes | Free for any use with a citation. Queries count against BigQuery's 1 TB a month, so they must be filtered and capped | Yes |

All five sources were checked on 4 Dec 2026 ([Data sources check](https://claude.ai/artifact/49QhtyDxHn2oqfe6ndSaQd)). Still to confirm on the Fuel Finder developer portal after sign-up: the exact fair use wording and rate limits, which so far come from a forum thread and a third-party client.

## How it fits together

Data flows one way, from collection through to the app:

1. **Collect (Python, scheduled by GitHub Actions).** Every 3 hours a script pulls only the Fuel Finder prices that changed since the last run, plus one full snapshot a day as a check. Station details are pulled once a week. Once a day it also pulls the Brent price from the EIA and the exchange rates from the ECB. Everything lands in raw BigQuery tables, unchanged. The script runs on GitHub's servers, not on one of our own computers, so nothing at home has to stay switched on and our PCs stay free for other use. A home PC run as a server would miss runs whenever it was off, and every missed run is a gap we can never fill. Collection fits inside free tiers:
   - GitHub Actions is free and unlimited on a public repo. A private repo gets about 2,000 free minutes a month, and a 1 to 2 minute run every 3 hours uses about 500.
   - BigQuery is free up to 10 GB of storage and 1 TB of queries a month, Change-only pulls keep all our tables to about 1 to 2 GB a year. Full snapshots every 3 hours would be about 10 GB a year and fill the cap.
   - A billing account with a £1 budget alert stops the no-card sandbox deleting our raw tables after 60 days (see Costs).
   - GitHub pauses scheduled runs on a public repo after 60 days without commits, so the pipeline health checks must flag a day with no new rows.

   No GPUs are needed here. Kaggle's free GPUs, or our own, only come in at the Model step.
2. **Clean (dbt in BigQuery).** dbt turns the raw tables into clean ones: prices per station per day, national averages, and a features table for the models. Automatic tests catch missing days, impossible prices (like 5p a litre) and duplicate stations.
3. **News (BigQuery).** A query pulls oil and energy headlines from GDELT, the free world news dataset already in BigQuery, filtered to keep it small and cheap.
4. **Model.** The price forecaster trains on the clean tables. The fine-tuned news model trains on Kaggle's free GPUs, then runs each week on our laptops through Ollama. Results are written back to BigQuery.
5. **Serve (FastAPI on Render).** A small API reads the forecasts and answers questions like "where should van 12 fill up on this route?"
6. **Show (Next.js on Vercel).** A web app with a station map, the fill-up advice, a savings tracker and the weekly briefing.
7. **Check (GitHub Actions and Playwright).** Every pull request runs the tests, and Playwright clicks through the app to check it still works.

## The models

There are two models, plus simple baselines that each one has to beat.

**1. Price forecaster (classic machine learning)**

- **National level first.** We predict next week's UK average petrol and diesel price from the oil price and exchange rate over the last few weeks. Pump prices follow oil with a delay, and they rise faster than they fall, so the model learns both effects.
- **Station level later.** Once our collector has 2 to 3 months of data, we predict each station's price as the national forecast plus that station's usual gap. For example, supermarkets are usually a few pence cheaper and motorway services much dearer.
- **Baselines:** "same as today", and "follow oil with a fixed delay".

**2. News model (the fine-tuning part)**

- **The task:** given a week's oil and energy headlines, predict whether the UK average pump price will go up, down or stay flat the following week. We'd count a move of less than 0.5p as flat.
- **Training data:** about 10 years of weekly headlines from GDELT, paired with what prices actually did. That's roughly 500 weeks, which is small, so we'd use LoRA fine-tuning. It only trains a small add-on to the model, so it works with little data.
- **The model:** a small open-weight model such as Qwen3 (4 to 8 billion parameters), fine-tuned with Unsloth on Kaggle's free GPUs, then run on our laptops with Ollama.
- **Compared against:** always guessing the most common answer, the same model before fine-tuning, and Claude Haiku. We'd report accuracy, cost per prediction and speed for each.

**Error analysis:** after each test run, we read every wrong prediction, sort them into causes (such as a sudden event, a slow-moving trend or a misleading headline), and fix the biggest cause first.

## Stages

The stages run in order, at roughly 5 to 8 hours a week each alongside our course. Who leads each stage is for us to decide together. One simple option is to swap the lead every stage, so we both learn everything, with the other person reviewing every pull request.

1. **Setup (week 1).** Create a shared GitHub repo, a Google Cloud project with BigQuery, and a .env file that git ignores. Register for Fuel Finder access.
2. **Daily collector (weeks 1 to 2).** A Python script saves Fuel Finder prices to BigQuery, scheduled by GitHub Actions. Starting this early matters most, because history only builds up from the day it starts.
3. **History and clean tables (weeks 2 to 4).** Load the weekly national prices, oil prices and exchange rates. Build the clean dbt tables and data tests.
4. **National price forecaster (weeks 4 to 6).** Build the baselines, then the model, scored against the success criteria.
5. **News dataset (weeks 5 to 7).** Pull the weekly headlines from GDELT, label each week with what prices did, and lock away the test weeks.
6. **Fine-tuning (weeks 7 to 9).** Score the untrained model and Claude first, then fine-tune on Kaggle, compare, and do error analysis.
7. **Station-level advice (weeks 9 to 11).** By now the collector has 2+ months of data. Add each station's usual gap, then fill-up advice and the savings simulation.
8. **App (weeks 10 to 13).** FastAPI on Render and Next.js on Vercel, with a map, the advice, the savings tracker and the weekly briefing. Playwright tests run in GitHub Actions.
9. **Write-up (week 14).** A README with the results table, a demo video, and our interview cheat sheets.

## Costs

We expect to spend about £0 to £5 in total. Nothing gets paid for without both of us agreeing first.

| Item | Expected cost | Notes |
| --- | --- | --- |
| BigQuery | £0 | Free each month up to 10 GB of storage and 1 TB of queries. Our fuel data is about 1 to 2 GB a year with change-only pulls. GDELT is the risk: a 10-year backfill could scan 4 to 7 TB, so it runs in monthly slices with a bytes-billed cap, and every query is dry-run first |
| Google Cloud billing account | £0 | The no-card sandbox deletes tables after 60 days, which would wipe our collected history. So we add a card, stay inside the free allowance, and set a £1 budget alert |
| Kaggle GPUs for fine-tuning | £0 | About 30 free GPU hours a week |
| Running our model (Ollama on our laptops) | £0 |  |
| Claude Haiku as a comparison | Under £1 used | The API needs a small credit top-up, about £5 |
| GitHub, GitHub Actions, Vercel, Render | £0 | Free tiers are enough for a student project. Actions is unlimited on a public repo. A private repo gets about 2,000 free minutes a month, and the collector uses about 500 |

## Risks and open questions

- **Fuel Finder terms:** the data is under the Open Government Licence, which allows use in a product. API users must also follow a fair use policy: show prices without bias, don't filter to favour suppliers, don't alter timestamps, and link to "Report a Discrepancy". Our "slow to pass on price drops" flag must follow the same rules.
- **Little station history:** history only starts the day our collector starts. That's why the collector comes first and station-level advice comes later.
- **Small news training set:** about 500 weeks is small, so the fine-tuned model may only just beat the untrained one. If it does, that's still a valid result, and we'll report it honestly.
- **GDELT cost:** one careless query on GDELT could use the whole free 1 TB. Every query gets a dry run and a maximum bytes billed (for example 100 GB), filters on the date partition, and selects only the columns it needs. The 10-year backfill runs in slices of 1 to 2 years a month, or we start with 3 to 5 years.
- **Keys and secrets:** API keys go only in .env (ignored by git) or the hosting provider's secret settings, never in code or chat.
- **Open question:** do we want fill-up advice for any UK route, or just around one area (such as Leicestershire) to start?

## Sources

- [Access the latest fuel prices and forecourt data via API or email](https://www.gov.uk/guidance/access-the-latest-fuel-prices-and-forecourt-data-via-api-or-email) (GOV.UK, updated 19 Oct 2026)
- [Fuel Finder collection](https://www.gov.uk/government/collections/fuel-finder) (GOV.UK)
- [Access fuel price data](https://www.gov.uk/guidance/access-fuel-price-data) (CMA, withdrawn 1 May 2026; describes the earlier interim scheme)
- [Weekly road fuel prices](https://www.gov.uk/government/statistics/weekly-road-fuel-prices) (DESNZ)
- [EIA API FAQ](https://www.eia.gov/opendata/faqs.php) and [EIA copyright and reuse](https://www.eia.gov/about/copyrights_reuse.php)
- [ECB data API](https://data.ecb.europa.eu/help/api/data) and [ECB disclaimer and copyright](https://www.ecb.europa.eu/services/disclaimer/html/index.en.html)
- [GDELT data](https://www.gdeltproject.org/data.html) and [partitioned GDELT tables in BigQuery](https://blog.gdeltproject.org/announcing-partitioned-gdelt-bigquery-tables/)
- [Data sources check](https://claude.ai/artifact/49QhtyDxHn2oqfe6ndSaQd) (our licence, limits and volume review, 4 Dec 2026)
- [BigQuery sandbox limits](https://cloud.google.com/bigquery/docs/sandbox) (Google Cloud)
- [GitHub Actions billing and included usage](https://docs.github.com/en/billing/concepts/product-billing/github-actions) (GitHub Docs)
