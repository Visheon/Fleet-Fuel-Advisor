# Data sources check: Fleet fuel advisor

Dec 4, 2026 · @Dominic

## Summary

All five sources in the plan can be used for £0, but two should be swapped and one collection setting needs changing to stay inside the BigQuery free tier.

- **Fuel Finder:** free, Open Government Licence plus a fair use policy for API users. Keep it.
- **Weekly road fuel prices (DESNZ):** free CSV under OGL v3, back to 2003. Keep it.
- **Brent via FRED:** swap to the EIA directly. FRED's terms ban using its content to train machine learning systems and limit commercial use. EIA data is US public domain.
- **GBP/USD via Bank of England:** swap to the European Central Bank. The Bank's spot exchange rates are licensed from third parties and excluded from its OGL licence. ECB rates are free to reuse with a citation.
- **GDELT:** free and unrestricted with a citation, but a 10-year news backfill could scan several TB, well past the 1 TB a month free query allowance. Backfill in monthly slices.
- **Storage:** storing a full Fuel Finder snapshot 8 times a day comes to roughly 10 GB a year, right at the 10 GB free cap. Storing only price changes brings everything to about 1 to 2 GB a year.

On the model, use the plan's open-weight route (a small Qwen3 model plus LoRA), not a model trained from scratch. On data, prefer openly licensed sources over proprietary free-tier APIs.

## Source by source

Every source is free to access. The differences are in auth, limits and what the licence lets us do with the data.

| Source | Access and auth | Rate limits | Licence and terms | Verdict |
| --- | --- | --- | --- | --- |
| [Fuel Finder](https://www.gov.uk/guidance/access-the-latest-fuel-prices-and-forecourt-data-via-api-or-email) | REST API with OAuth 2.0 client credentials, after a GOV.UK One Login sign-up. CSV download or email link, no sign-up, refreshed twice a day. API serves about 7,500 stations in batches of 500, with an incremental `effective-start-timestamp` filter ([community client](https://github.com/hoyla/fuel-finder)) | No published number. The fair use policy (quoted second-hand) lets the aggregator throttle heavy users | OGL plus a fair use policy for API users: show prices unbiased, don't filter to favour suppliers, don't alter timestamps, link to "Report a Discrepancy" ([forum thread](https://community.openstreetmap.org/t/uk-gov-fuel-finder-open-data/141220)). Commercial use allowed under OGL | Keep. Confirm terms on the developer portal after sign-up |
| [Weekly road fuel prices](https://www.gov.uk/government/statistics/weekly-road-fuel-prices) (DESNZ) | Plain CSV, no auth. Two files: 2003 to 2017 and 2018 to 2026 | None needed, one download a week | OGL v3, commercial use allowed with attribution | Keep |
| Brent via [FRED](https://fred.stlouisfed.org/docs/api/terms_of_use.html) | Free API key | [120 requests a minute](https://fred.stlouisfed.org/docs/api/fred/errors.html) | [Legal terms](https://fred.stlouisfed.org/legal/terms_of_use.html) prohibit use "in connection with the development or training of any... machine learning" system, and limit commercial use | Swap to EIA |
| Brent via [EIA](https://www.eia.gov/opendata/faqs.php) | Free API key | Stay under about 9,000 requests an hour and 5 a second. Max 5,000 rows a call | [Public domain](https://www.eia.gov/about/copyrights_reuse.php), cite "Source: U.S. Energy Information Administration". No endorsement claims | Use this |
| GBP/USD via [Bank of England](https://www.bankofengland.co.uk/boeapps/database/help.asp) | CSV URL, no key, up to 300 series a call | None published, but the Bank can restrict "excessive use" | Database is OGL, but [selected exchange rates](https://www.bankofengland.co.uk/legal) are third-party licensed (Bloomberg or LSEG) and excluded. LSEG content can't be republished without consent | Swap to ECB |
| GBP/USD via [ECB](https://data.ecb.europa.eu/help/api/data) | Data API, no key. Series `EXR/D.USD+GBP.EUR.SP00.A` as CSV. Published about 16:00 CET each working day | None published | [Free use with the ECB cited](https://www.ecb.europa.eu/services/disclaimer/html/index.en.html). [Reference rates](https://www.ecb.europa.eu/stats/policy_and_exchange_rates/euro_reference_exchange_rates/html/index.en.html) are "for information purposes only" | Use this. GBP/USD = USD per EUR ÷ GBP per EUR |
| [GDELT](https://www.gdeltproject.org/data.html) in BigQuery | Public dataset `gdelt-bq.gdeltv2`, partitioned by day. Querying uses our Google Cloud project | Our 1 TB a month free query allowance | "Unlimited and unrestricted use for any academic, commercial, or governmental use", with a citation and link to gdeltproject.org | Keep, with query limits (see below) |

Two details from the Fuel Finder rules matter for the app. The "slow to pass on price drops" flag must be based on the data as published, without filtering to favour any supplier. The fair use quote and API details come from a forum and a third-party client, because the developer portal sits behind sign-up, so they need checking in stage 1.

## Data volume and the free tier

With change-only Fuel Finder pulls, storage stays around 1 to 2 GB a year, well inside the 10 GB free cap. These are my estimates, assuming about 7,500 stations, 3 fuels each and about 150 bytes a stored row.

| Source | Rows a day | Storage a year | Notes |
| --- | --- | --- | --- |
| Fuel Finder prices, full snapshot every 3 hours (as planned) | about 180,000 | about 10 GB | Hits the cap in year 1. Raw JSON could be 2 to 3 times bigger |
| Fuel Finder prices, changes only (recommended) | about 10,000 to 25,000 | about 0.5 to 1.5 GB | Use the incremental timestamp filter, plus one full snapshot a day as a check |
| Fuel Finder station details, weekly snapshot | about 1,000 (7,500 a week) | about 0.4 GB | Addresses, brand, opening hours rarely change |
| Weekly road fuel prices | under 1 (52 a year, plus about 1,200 history rows once) | under 1 MB |  |
| Brent (EIA) and GBP/USD (ECB) | 1 to 2 each | under 1 MB |  |
| GDELT news extract we keep | a few hundred to a few thousand | about 0.1 to 0.5 GB once, then small | The GDELT tables themselves stay in Google's project and cost us no storage |

Queries are the real risk, not storage. The free tier gives 1 TB of scanned data a month. GDELT's news table (GKG) was 3.6 TB in 2016 and has grown since. A 2016 test scanned about 1 GB a day of partitions for a few columns ([GDELT blog](https://blog.gdeltproject.org/announcing-partitioned-gdelt-bigquery-tables/)). On that rate, a 10-year backfill could scan 4 to 7 TB, so it can't fit in one month. Weekly top-ups after that come to roughly 10 to 30 GB a month, which is fine.

Ways to keep GDELT inside the allowance:

1. Dry-run every query and set a maximum bytes billed (for example 100 GB) so a mistake fails instead of costing money.
2. Always filter on `_PARTITIONTIME` and select only the columns needed.
3. Backfill in slices of about 1 to 2 years a month, or start with 3 to 5 years of history instead of 10.
4. Save the filtered oil and energy extract into our own table once, and train from that.

## Flags and free alternatives

No source in the plan costs money, but three need action.

| Flag | Problem | Free fix |
| --- | --- | --- |
| Restricted: FRED | Terms ban use in training machine learning systems and limit commercial use | Pull Brent spot price straight from the EIA API (public domain) |
| Restricted: Bank of England spot FX | Exchange rates are third-party licensed and excluded from OGL | ECB reference rates, crossed to get GBP/USD |
| Cost risk: GDELT | A careless backfill can pass 1 TB of scanning in one query | Dry runs, a bytes-billed cap, monthly slices |
| Unverified: Fuel Finder API | Rate limits and fair use wording come second-hand. Early users reported 403 errors until their account was approved | Register in week 1. The CSV route (twice a day, no sign-up, OGL only) is a fallback |
| Unreliable: Fuel Finder history | Only current prices, no history | Already handled: the collector starts in week 1 |

I'd avoid proprietary free-tier APIs as replacements, such as commercial oil or currency APIs. Their free tiers often cap calls, ban redistribution, or change terms without notice.

## Open source vs open weights

"Open weights" is a word for models, not data, so the question splits in two: which data licences to use, and which kind of model to use.

- **Open data** is a dataset published under a licence that lets anyone reuse it, such as the UK Open Government Licence (OGL), CC-BY, or US public domain. You keep the right to use it even if the publisher changes their mind later.
- **Open weights** means a model's trained parameters are published, so you can download, run and fine-tune it yourself. The training data and code usually aren't published, which is why it isn't the same as fully "open source".

### For the data

|  | Open data (OGL, CC-BY, public domain) | Proprietary free-tier API |
| --- | --- | --- |
| Cost | Free | Free up to a cap, then paid |
| Rights | Reuse, commercial use and redistribution, with a citation | Set by the provider. Often no redistribution or ML training |
| Stability | Licence can't be pulled from data you already have | Terms, limits and prices can change at any time |
| Examples here | Fuel Finder, DESNZ weekly prices, EIA, ECB, GDELT | FRED's terms behave like this, despite it being free |

**Use open data.** Every source this project needs is available that way.

### For the model

|  | Open-weight pretrained model + LoRA | Train from scratch |
| --- | --- | --- |
| Data needed | Hundreds of labelled examples work, which fits our about 500 weeks | Billions of words to learn language at all |
| Compute | Fits Kaggle's free GPUs | Far beyond any free tier |
| Cost | £0 | Not feasible at £0 |
| What it shows employers | Fine-tuning, evaluation, LoRA | Mostly a compute bill |

**Use an open-weight model for the news model**, as the plan already says. The small [Qwen3](https://qwenlm.github.io/blog/qwen3/) models are released under Apache 2.0, which allows commercial use. Check the licence of whichever version you pick, since some newer Qwen releases add limits ([eWeek](https://www.eweek.com/news/alibaba-qwen3-8-27b-license-apac-china/)).

The price forecaster is the one place where training from scratch is right. It's a small tabular model trained only on our own numbers, so there's nothing useful to borrow.

## Suggested plan changes

These aren't in the plan yet. I'll apply them once you say go.

- [x] Data sources table: replace "FRED or the US EIA" with EIA only, and "Bank of England" with ECB reference rates. Mark all five as checked.
- [x] Collect step: pull Fuel Finder prices as changes only, with one full snapshot a day, and station details weekly.
- [x] Costs and risks: add the GDELT backfill limit (bytes-billed cap, monthly slices) and the Fuel Finder fair use rules.
- [ ] Sources: add the pages cited here.

## Sources

- [Fuel Finder API and CSV guidance](https://www.gov.uk/guidance/access-the-latest-fuel-prices-and-forecourt-data-via-api-or-email) and [Fuel Finder collection](https://www.gov.uk/government/collections/fuel-finder) (GOV.UK, updated 19 Oct 2026)
- [Fuel Finder open data thread](https://community.openstreetmap.org/t/uk-gov-fuel-finder-open-data/141220) (OpenStreetMap forum, Feb 2026) and [hoyla/fuel-finder](https://github.com/hoyla/fuel-finder) (third-party client)
- [Weekly road fuel prices](https://www.gov.uk/government/statistics/weekly-road-fuel-prices) (DESNZ, updated 1 Dec 2026)
- [FRED API terms](https://fred.stlouisfed.org/docs/api/terms_of_use.html), [FRED legal terms](https://fred.stlouisfed.org/legal/terms_of_use.html), [FRED API errors and limits](https://fred.stlouisfed.org/docs/api/fred/errors.html)
- [EIA API FAQ](https://www.eia.gov/opendata/faqs.php), [EIA API terms](https://www.eia.gov/opendata/terms-of-service.php), [EIA copyright and reuse](https://www.eia.gov/about/copyrights_reuse.php)
- [Bank of England database help](https://www.bankofengland.co.uk/boeapps/database/help.asp), [Bank of England legal](https://www.bankofengland.co.uk/legal)
- [ECB data API](https://data.ecb.europa.eu/help/api/data), [ECB reference rates](https://www.ecb.europa.eu/stats/policy_and_exchange_rates/euro_reference_exchange_rates/html/index.en.html), [ECB disclaimer and copyright](https://www.ecb.europa.eu/services/disclaimer/html/index.en.html)
- [GDELT data](https://www.gdeltproject.org/data.html), [GDELT partitioned BigQuery tables](https://blog.gdeltproject.org/announcing-partitioned-gdelt-bigquery-tables/)
- [Qwen3 release](https://qwenlm.github.io/blog/qwen3/), [Qwen licensing changes](https://www.eweek.com/news/alibaba-qwen3-8-27b-license-apac-china/)
