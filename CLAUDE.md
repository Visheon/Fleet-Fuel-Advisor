# Instructions for Claude in this repo

## Project
Fleet Fuel Advisor. Plan: docs/project-plan.md. Data rules: docs/data-sources-check.md.
Two developers, Brandon and Dom, both new to this stack. Brandon is on a Mac (16 GB) and uses GitHub Desktop.

## Stack
Python, BigQuery + dbt, GitHub Actions, Kaggle + Unsloth, Ollama, FastAPI (Render), Next.js + TypeScript (Vercel), Playwright.

## Start of every session
1. Pull the latest `main`.
2. List open pull requests and branches.
3. Read PROGRESS.md.
4. Warn if the task overlaps a file or folder someone else owns in PROGRESS.md.

## End of every step
Update PROGRESS.md, then give the full numbered "save your work to GitHub" steps.

## Rules
- Very low-level, numbered steps. One recommended path, not a list of options.
- Say exactly which outputs to send back after each step.
- Never ask for API keys in chat or code. Keys go in `.env` (git-ignored) or the host's secret settings. `.env.example` lists the names only.
- Never commit: `.env`, `node_modules/`, secrets, model files (`*.gguf`, `*.safetensors`).
- Branches: `<name>/<step>`, e.g. `dom/fuel-finder-collector`. Open a draft PR early. The other person reviews before merge.
- Don't decide who leads a stage. Brandon and Dom decide that together.

## Costs
- Target spend £0, except about £5 Claude API credit for the Haiku comparison.
- Give the expected cost in pounds before anything that spends money, and wait for a yes.
- Every BigQuery / GDELT query: dry run first, `maximum_bytes_billed` set (e.g. 100 GB), filter on `_PARTITIONTIME`, select only needed columns.
- Fuel Finder: change-only pulls every 3 hours, one full snapshot a day, station details weekly.

## Rigour
Success criteria are fixed in the plan. Locked test set, baselines first, error analysis, cost per prediction.
