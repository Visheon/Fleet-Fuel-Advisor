# Volatility index for the dashboard

## Question

Which volatility index should the final dashboard show, and where does its data come from?

## Answer

Build our own **Fuel Volatility Index** (0 to 100) from data we already collect or plan to collect, all openly licensed. Don't use the CBOE Crude Oil Volatility Index (OVX): its data is proprietary, and the free copy on FRED falls under FRED's ban on use in training machine learning models.

## How it works

Three parts, each turned into a percentile against its own history, so 0 is the calmest it has been and 100 the most volatile:

| Part | Measures | Source and licence | History |
| --- | --- | --- | --- |
| Oil volatility | 20-day realised volatility of Brent: standard deviation of daily log returns x sqrt(252) | EIA daily Brent, public domain | 1987 onwards |
| UK pump volatility | 8-week standard deviation of weekly % changes in the national average petrol and diesel price | DESNZ weekly road fuel prices, OGL v3 | 2003 onwards |
| Forecourt spread | Interquartile range of today's prices across stations, per fuel | Our Fuel Finder collector, OGL | 5 Dec 2026 onwards |

**Fuel Volatility Index** = average of the oil and pump percentiles. The forecourt spread is shown next to it rather than mixed in, because it has only a few weeks of history at first.

On the dashboard: the index as one number with a band (calm 0 to 33, normal 34 to 66, volatile 67 to 100), a line chart of the last 2 years, and one sentence on what it means for fill-up advice. For example, in a volatile week the advice says "fill up now" with less confidence.

## Why it's useful beyond the chart

- It's a candidate feature for the national price forecaster (stage 4): volatile weeks are where "same as last week" fails.
- It gives error analysis a natural split: is the model worse in volatile weeks?
- It's easy to explain in an interview, and it's built from first principles, not bought.

## Cost

£0. It's a small dbt model on tables that stage 3 loads anyway. Brent and DESNZ together are under 20,000 rows. Each daily refresh scans under 10 MB.

## Sources

- [EIA open data](https://www.eia.gov/opendata/faqs.php) and [EIA copyright and reuse](https://www.eia.gov/about/copyrights_reuse.php)
- [Weekly road fuel prices](https://www.gov.uk/government/statistics/weekly-road-fuel-prices) (DESNZ)
- [FRED legal terms](https://fred.stlouisfed.org/legal/terms_of_use.html) (machine learning restriction), see `docs/data-sources-check.md`

## Suggested plan changes

- [ ] Stage 3: add a `fuel_volatility_index` dbt model (weekly and daily), with a test that it stays between 0 and 100.
- [ ] Stage 4: try the index as a forecaster feature, and report errors split by calm, normal and volatile weeks.
- [ ] Stage 8: show the index on the dashboard, with the source line "Oil: U.S. Energy Information Administration. UK prices: DESNZ, OGL v3."
