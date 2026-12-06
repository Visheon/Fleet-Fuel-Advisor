# Limited Google Cloud access for Claude Code

Claude Code on our Macs gets its own Google Cloud identity, the service account `claude-code-dev`. It can read the raw data, build and query tables in one development dataset, and look at the collector's runs and logs. It cannot change the collector, read secrets, touch billing or permissions, or delete anything outside its own dataset.

There is no key file. Each of us signs in to Google Cloud as ourselves, and `gcloud` borrows the service account's permissions for an hour at a time ("impersonation"). Nothing secret is stored in the repo or on disk.

| Claude Code can | Claude Code cannot |
| --- | --- |
| Read `raw_fuel_finder` (prices, stations, run log) | Change or delete raw data |
| Create, change and delete tables in `dev_analysis` | Touch any other dataset |
| Run BigQuery queries, capped at 30 GB scanned a day | Read the Fuel Finder keys in Secret Manager |
| See Cloud Run jobs, their runs and logs | Deploy, run or delete Cloud Run jobs or schedules |
| | Change permissions, billing or the project |

A second layer lives in `.claude/settings.json`: Claude Code refuses `gcloud iam`, `gcloud secrets`, `gcloud billing`, `gcloud projects`, `bq rm` and reading `.env`, and asks first before any query, load, deploy or push.

## Expected cost: £0

A service account and IAM roles are free. BigQuery queries come out of the 1 TB a month free allowance, and the 30 GB a day cap means that even hitting the cap every day stays under 1 TB a month (31 x 30 GB = 930 GB). Every query is still dry-run first. The `GRANT` statements in step 2 scan nothing.

## One-time setup (owner of the Google Cloud project, in Cloud Shell)

Open [Cloud Shell](https://console.cloud.google.com/?cloudshell=true) and paste each block one at a time.

### 1. Create the service account and the development dataset

```bash
gcloud config set project fleet-fuel-advisor
gcloud iam service-accounts create claude-code-dev --display-name "Claude Code (limited dev access)"
bq --location=europe-west2 mk --dataset \
  --description "Scratch and development tables. Safe to delete." fleet-fuel-advisor:dev_analysis
```

### 2. Give it only the roles in the table above

```bash
SA=claude-code-dev@fleet-fuel-advisor.iam.gserviceaccount.com
for ROLE in roles/bigquery.jobUser roles/run.viewer roles/logging.viewer; do
  gcloud projects add-iam-policy-binding fleet-fuel-advisor \
    --member "serviceAccount:$SA" --role "$ROLE" --condition=None --quiet > /dev/null
done
bq query --use_legacy_sql=false --location=europe-west2 \
  "GRANT \`roles/bigquery.dataViewer\` ON SCHEMA \`fleet-fuel-advisor.raw_fuel_finder\` TO 'serviceAccount:$SA'"
bq query --use_legacy_sql=false --location=europe-west2 \
  "GRANT \`roles/bigquery.dataEditor\` ON SCHEMA \`fleet-fuel-advisor.dev_analysis\` TO 'serviceAccount:$SA'"
echo "done"
```

### 3. Let each of us borrow it

Replace the two addresses with the Google accounts Brandon and Dom sign in to Google Cloud with.

```bash
SA=claude-code-dev@fleet-fuel-advisor.iam.gserviceaccount.com
for WHO in user:BRANDON_GOOGLE_EMAIL user:DOM_GOOGLE_EMAIL; do
  gcloud iam service-accounts add-iam-policy-binding $SA \
    --member "$WHO" --role roles/iam.serviceAccountTokenCreator > /dev/null
done
echo "done"
```

Brandon also needs to be able to open the project: the owner adds Brandon's Google account on the [IAM page](https://console.cloud.google.com/iam-admin/iam?project=fleet-fuel-advisor) with the role **Viewer**, if it isn't there already.

### 4. Cap how much it can query

1. Open [Quotas](https://console.cloud.google.com/iam-admin/quotas?project=fleet-fuel-advisor).
2. Filter for `Query usage per day per user` (BigQuery API).
3. Tick it, click **Edit quotas**, set **30 GiB** (30,720 MiB), and submit.

This cap applies to each identity separately, so it also stops one runaway query loop from Claude Code eating the month's free terabyte.

## On each Mac

1. Install the Google Cloud CLI: download the macOS ARM package from [cloud.google.com/sdk/docs/install](https://cloud.google.com/sdk/docs/install), unpack it in your home folder, run `./google-cloud-sdk/install.sh`, then open a new Terminal window.
2. Sign in as yourself: `gcloud auth login`
3. Point at the project and borrow the service account:

```bash
gcloud config set project fleet-fuel-advisor
gcloud config set auth/impersonate_service_account claude-code-dev@fleet-fuel-advisor.iam.gserviceaccount.com
gcloud auth application-default login --impersonate-service-account claude-code-dev@fleet-fuel-advisor.iam.gserviceaccount.com
```

4. Check it works and is limited:

```bash
bq ls fleet-fuel-advisor:raw_fuel_finder
gcloud run jobs list --region europe-west2
gcloud secrets list
```

The first two should list tables and the three `fuel-` jobs. The last one must fail with `PERMISSION_DENIED`: that proves the limit works.

To go back to your own full access for admin work, run `gcloud config unset auth/impersonate_service_account` (and set it again afterwards).
