# Who's doing what

Update this at the start and end of every step, in the same pull request as the work.

## Now

| Who | Step | Branch | Files / folders they own | Status |
| --- | --- | --- | --- | --- |

## Done

| Date | Who | Step | PR |
| --- | --- | --- | --- |
| 8 Dec 2026 | Brandon | Volatility index table built: `dev_analysis.fuel_volatility_index`, 1,212 weeks (Aug 2003 to 30 Nov 2026), range 0.7 to 99.3. Week of 30 Nov: 93.9, volatile | none |
| 6 Dec 2026 | Brandon | History loader live: DESNZ weekly (1,226 weeks) and EIA Brent (10,033 days) into `raw_reference`, loaded daily by fuel-snapshot | #8 |
| 5 Dec 2026 | Dom | Collector live on Cloud Run: changes every 3h, daily snapshot 06:45, stations Mondays 07:30, into BigQuery `raw_fuel_finder`. First runs: 26,596 prices, 8,166 stations | #4 |
| 5 Dec 2026 | Brandon | Repo setup + Fuel Finder snapshot collector | #1, #2 |
| 5 Dec 2026 | Dom | Fuel Finder firewall test: GitHub Actions blocked (403), London Cloud Run gets through. Collector moves to Cloud Run | this PR |
| 4 Dec 2026 | Dom | Data sources check | (committed to main) |

## Stage leads

Decided together. Fill in as you agree them.

| Stage | Lead | Reviewer |
| --- | --- | --- |
| 1. Setup | | |
| 2. Daily collector | | |
