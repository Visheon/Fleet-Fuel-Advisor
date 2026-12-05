# Who's doing what

Update this at the start and end of every step, in the same pull request as the work.

## Now

| Who | Step | Branch | Files / folders they own | Status |
| --- | --- | --- | --- | --- |
| Dom | Research | `dom/research` | `docs/research/` | In progress |
| (whoever takes it) | Repo setup + daily Fuel Finder snapshot + @claude workflow | `<name>/fuel-finder-collector` | `.gitignore`, `README.md`, `CLAUDE.md`, `PROGRESS.md`, `collector/`, `tests/`, `.github/workflows/`, `.claude/` | In review |
| Dom | Fuel Finder collector on Cloud Run + BigQuery (changes every 3h, daily snapshot, weekly stations) | `dom/cloud-run-collector` | `collector/cloud_job.py`, `tests/test_cloud_job.py`, `Dockerfile`, `.dockerignore`, `deploy/`, `requirements.txt`, `collector/requirements.txt` | In review |

## Done

| Date | Who | Step | PR |
| --- | --- | --- | --- |
| 5 Dec 2026 | Dom | Collector live on Cloud Run: changes every 3h, daily snapshot 06:45, stations Mondays 07:30, into BigQuery `raw_fuel_finder`. First runs: 26,596 prices, 8,166 stations | #5 |
| 5 Dec 2026 | Brandon | Repo setup + Fuel Finder snapshot collector | #1, #2 |
| 5 Dec 2026 | Dom | Fuel Finder firewall test: GitHub Actions blocked (403), London Cloud Run gets through. Collector moves to Cloud Run | this PR |
| 4 Dec 2026 | Dom | Data sources check | (committed to main) |

## Stage leads

Decided together. Fill in as you agree them.

| Stage | Lead | Reviewer |
| --- | --- | --- |
| 1. Setup | | |
| 2. Daily collector | | |
