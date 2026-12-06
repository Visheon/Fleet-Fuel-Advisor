# Deploy the Fuel Finder collector to Cloud Run

The collector runs as three Cloud Run jobs in London (europe-west2), each started by a Cloud Scheduler schedule, and loads raw rows into BigQuery. It can't run on GitHub Actions because Fuel Finder's firewall blocks GitHub's servers (tested 5 Dec 2026).

| Cloud Run job | What it pulls | Schedule (UK time) | BigQuery table |
| --- | --- | --- | --- |
| `fuel-changes` | Prices changed since the last good run | Every 3 hours at :15 | `raw_fuel_finder.fuel_prices` (`pull_type = 'changes'`) |
| `fuel-snapshot` | Every station's current prices | Daily 06:45 | `raw_fuel_finder.fuel_prices` (`pull_type = 'snapshot'`) |
| `fuel-stations` | Station details, as raw JSON | Mondays 07:30 | `raw_fuel_finder.stations` |

Every run also writes one row to `raw_fuel_finder.collector_runs` (status `ok` or `failed`, with the error). The schedules never overlap, so Fuel Finder only ever sees one request at a time, at most 60 a minute.

## Expected cost: £0

Everything stays inside the free tiers, which are per billing account and reset monthly:

| Service | Free each month | We use about |
| --- | --- | --- |
| Cloud Run jobs | 240,000 vCPU-seconds, 450,000 GiB-seconds | 30,000 vCPU-seconds (10 runs a day, about 1.5 minutes each) |
| Cloud Scheduler | 3 schedules | 3 schedules (don't add a fourth) |
| Secret Manager | 6 secret versions, 10,000 reads | 2 versions, about 600 reads |
| Artifact Registry | 0.5 GB storage | about 0.15 GB (the cleanup policy keeps the newest 2 images) |
| BigQuery | 10 GB storage, 1 TB queries; load jobs are always free | about 2 to 3 GB a year |

London is a "tier 2" Cloud Run region, and Google applies the free tier as a discount at tier 1 prices, so a tiny remainder in pence is possible. The $1 budget and spend cap catch anything unexpected.

## One-time setup (Cloud Shell)

Open [Cloud Shell](https://console.cloud.google.com/?cloudshell=true) and paste each block one at a time. If a command says something "already exists", that's fine: carry on.

### 1. Point Cloud Shell at the project

```bash
gcloud config set project fleet-fuel-advisor
gcloud config set run/region europe-west2
gcloud scheduler jobs list --location europe-west2
gcloud run jobs list
```

Send back: the output of the last two commands (it should list nothing, or only the earlier London test).

### 2. Turn on the services

```bash
gcloud services enable run.googleapis.com cloudscheduler.googleapis.com \
  secretmanager.googleapis.com artifactregistry.googleapis.com bigquery.googleapis.com
```

Send back: the last line it prints.

### 3. Store the Fuel Finder keys in Secret Manager

The keys are typed into Cloud Shell only. Nothing is shown on screen or saved in the command history. Never paste them into chat.

```bash
gcloud secrets create fuel-finder-client-id --replication-policy=user-managed --locations=europe-west2
gcloud secrets create fuel-finder-client-secret --replication-policy=user-managed --locations=europe-west2
read -s -p "Paste the Fuel Finder CLIENT ID, then press Enter: " V; echo; printf '%s' "$V" | gcloud secrets versions add fuel-finder-client-id --data-file=-; unset V
read -s -p "Paste the Fuel Finder CLIENT SECRET, then press Enter: " V; echo; printf '%s' "$V" | gcloud secrets versions add fuel-finder-client-secret --data-file=-; unset V
```

Send back: the "Created version [1]" lines (they don't contain the keys).

### 4. Create the BigQuery dataset

```bash
bq --location=europe-west2 mk --dataset \
  --description "Raw data, loaded unchanged" fleet-fuel-advisor:raw_fuel_finder
```

The job creates its three tables itself on the first run.

### 5. Create the service account the jobs run as

```bash
SA=fuel-collector@fleet-fuel-advisor.iam.gserviceaccount.com
gcloud iam service-accounts create fuel-collector --display-name "Fuel Finder collector"
for ROLE in roles/bigquery.jobUser roles/bigquery.dataEditor roles/run.invoker; do
  gcloud projects add-iam-policy-binding fleet-fuel-advisor \
    --member "serviceAccount:$SA" --role "$ROLE" --condition=None --quiet > /dev/null
done
for S in fuel-finder-client-id fuel-finder-client-secret; do
  gcloud secrets add-iam-policy-binding $S \
    --member "serviceAccount:$SA" --role roles/secretmanager.secretAccessor > /dev/null
done
echo "done"
```

It can write to BigQuery, read the two secrets, and start the jobs (that last one is for Cloud Scheduler).

### 6. Create the image store, with a cleanup policy

```bash
gcloud artifacts repositories create collector --repository-format=docker \
  --location=europe-west2 --description "Fuel collector images"
cd ~ && git clone https://github.com/Visheon/Fleet-Fuel-Advisor.git; cd ~/Fleet-Fuel-Advisor && git pull
gcloud artifacts repositories set-cleanup-policies collector --location=europe-west2 \
  --policy=deploy/artifact-cleanup-policy.json --no-dry-run
```

## Build and deploy (first time, and after every code change)

### 7. Build the image and push it

```bash
cd ~/Fleet-Fuel-Advisor && git checkout main && git pull
IMAGE=europe-west2-docker.pkg.dev/fleet-fuel-advisor/collector/fuel-collector:latest
gcloud auth configure-docker europe-west2-docker.pkg.dev --quiet
docker build -t $IMAGE . && docker push $IMAGE
```

To test a branch before it's merged, replace `main` with the branch name.

Send back: the last 3 lines.

### 8. Create or update the three jobs

```bash
IMAGE=europe-west2-docker.pkg.dev/fleet-fuel-advisor/collector/fuel-collector:latest
SA=fuel-collector@fleet-fuel-advisor.iam.gserviceaccount.com
for MODE in changes snapshot stations; do
  gcloud run jobs deploy fuel-$MODE --image $IMAGE --region europe-west2 \
    --args $MODE --service-account $SA \
    --set-secrets FUEL_FINDER_CLIENT_ID=fuel-finder-client-id:latest,FUEL_FINDER_CLIENT_SECRET=fuel-finder-client-secret:latest \
    --set-env-vars BQ_DATASET=raw_fuel_finder,BQ_LOCATION=europe-west2 \
    --cpu 1 --memory 512Mi --task-timeout 15m --max-retries 1
done
```

### 9. Run each job once by hand

One at a time, waiting for each to finish:

```bash
gcloud run jobs execute fuel-snapshot --region europe-west2 --wait
gcloud run jobs execute fuel-changes --region europe-west2 --wait
gcloud run jobs execute fuel-stations --region europe-west2 --wait
```

If one fails, read its log:

```bash
gcloud logging read 'resource.type="cloud_run_job"' --limit 30 --freshness 1h --format 'value(textPayload)'
```

Then check the run log in BigQuery. Dry run first, so you see how much it would scan:

```bash
Q='SELECT mode, status, rows_loaded, error FROM `fleet-fuel-advisor.raw_fuel_finder.collector_runs` WHERE started_at >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL 1 DAY) ORDER BY started_at'
bq query --use_legacy_sql=false --dry_run "$Q"
bq query --use_legacy_sql=false --maximum_bytes_billed=100000000 "$Q"
```

Send back: the output of the `execute` commands (or the log if one failed) and the table from the last command. Expect 3 `ok` rows: about 20,000 rows for the snapshot, a few hundred to a few thousand for changes, and about 7,500 for stations.

### 10. Add the three schedules

Only after step 9 works. These are the 3 free Cloud Scheduler slots.

```bash
SA=fuel-collector@fleet-fuel-advisor.iam.gserviceaccount.com
RUN=https://run.googleapis.com/v2/projects/fleet-fuel-advisor/locations/europe-west2/jobs
gcloud scheduler jobs create http fuel-changes-every-3h --location europe-west2 \
  --schedule "15 */3 * * *" --time-zone "Europe/London" \
  --uri "$RUN/fuel-changes:run" --http-method POST --oauth-service-account-email $SA
gcloud scheduler jobs create http fuel-snapshot-daily --location europe-west2 \
  --schedule "45 6 * * *" --time-zone "Europe/London" \
  --uri "$RUN/fuel-snapshot:run" --http-method POST --oauth-service-account-email $SA
gcloud scheduler jobs create http fuel-stations-weekly --location europe-west2 \
  --schedule "30 7 * * 1" --time-zone "Europe/London" \
  --uri "$RUN/fuel-stations:run" --http-method POST --oauth-service-account-email $SA
gcloud scheduler jobs list --location europe-west2
```

Send back: the output of the last command.

## Add the history loader (DESNZ weekly prices + EIA Brent)

The daily `fuel-snapshot` job also runs `reference` mode straight after the snapshot. It replaces `raw_reference.desnz_weekly_prices` and `raw_reference.eia_brent_daily` with a fresh full copy. No new schedule is needed, so we stay on 3. Each mode is logged separately in `collector_runs`, and if one fails the other still runs. Cost: £0. It's about 4 extra seconds a day and one more secret version (3 of the 6 free).

Run once in Cloud Shell, as the project owner, after the code is on `main`:

```bash
gcloud config set project fleet-fuel-advisor
SA=fuel-collector@fleet-fuel-advisor.iam.gserviceaccount.com
DEV=claude-code-dev@fleet-fuel-advisor.iam.gserviceaccount.com
bq --location=europe-west2 mk --dataset --description "Raw reference data, loaded unchanged" fleet-fuel-advisor:raw_reference
bq query --use_legacy_sql=false --location=europe-west2 "GRANT \`roles/bigquery.dataViewer\` ON SCHEMA \`fleet-fuel-advisor.raw_reference\` TO 'serviceAccount:$DEV'"
gcloud secrets create eia-api-key --replication-policy=user-managed --locations=europe-west2
read -s -p "Paste the EIA API key, then press Enter: " V; echo; printf '%s' "$V" | gcloud secrets versions add eia-api-key --data-file=-; unset V
gcloud secrets add-iam-policy-binding eia-api-key --member "serviceAccount:$SA" --role roles/secretmanager.secretAccessor > /dev/null
```

Then rebuild the image (step 7) and update the snapshot job:

```bash
IMAGE=europe-west2-docker.pkg.dev/fleet-fuel-advisor/collector/fuel-collector:latest
gcloud run jobs update fuel-snapshot --region europe-west2 --image $IMAGE \
  --args snapshot,reference \
  --update-secrets EIA_API_KEY=eia-api-key:latest \
  --update-env-vars REF_DATASET=raw_reference
gcloud run jobs execute fuel-snapshot --region europe-west2 --wait
gcloud logging read 'resource.type="cloud_run_job" AND textPayload:("DESNZ" OR "EIA" OR "FAILED")' --limit 10 --freshness 30m --format 'value(textPayload)'
```

Expected: `DESNZ: about 1,170 weeks` and `EIA Brent: about 10,000 days`, with no `FAILED` line.

## How changes-only pulls work

`fuel-changes` asks Fuel Finder for prices with `effective-start-timestamp` set to 15 minutes before the last good `changes` or `snapshot` run started (read from `collector_runs`). If there's no good run in the last 3 days, it looks back 1 day, and the daily snapshot covers the rest. The 15-minute overlap means a few rows arrive twice; dbt removes duplicates later. Values are stored as text exactly as published, so nothing is changed on the way in.
