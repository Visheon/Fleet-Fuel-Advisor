-- Fuel Volatility Index: one row per week, 0 (calmest on record) to 100 (most volatile).
-- See docs/research/2026-12-06-volatility-index.md for the reasoning.
--
-- Reads raw_reference (about 1 MB) and writes dev_analysis.fuel_volatility_index.
-- First version for the dashboard. It ranks each week against the WHOLE history,
-- including later weeks, so don't use it as a forecaster feature as it stands:
-- that needs a version that only looks backwards (stage 4).
--
-- Run (dry run first, then for real):
--   bq query --use_legacy_sql=false --dry_run < analysis/fuel_volatility_index.sql
--   bq query --use_legacy_sql=false --maximum_bytes_billed=104857600 < analysis/fuel_volatility_index.sql

CREATE OR REPLACE TABLE `fleet-fuel-advisor.dev_analysis.fuel_volatility_index` AS
WITH
pump AS (  -- UK average pump prices, pence a litre, one row per Monday
  SELECT
    SAFE.PARSE_DATE('%d/%m/%Y', week_date) AS week,
    SAFE_CAST(petrol_pump_ppl AS FLOAT64) AS petrol,
    SAFE_CAST(diesel_pump_ppl AS FLOAT64) AS diesel
  FROM `fleet-fuel-advisor.raw_reference.desnz_weekly_prices`
  WHERE SAFE.PARSE_DATE('%d/%m/%Y', week_date) IS NOT NULL
  QUALIFY ROW_NUMBER() OVER (PARTITION BY week ORDER BY source_url) = 1
),
pump_changes AS (  -- week-on-week change, as a fraction
  SELECT
    week,
    petrol,
    diesel,
    SAFE_DIVIDE(petrol, LAG(petrol) OVER (ORDER BY week)) - 1 AS petrol_chg,
    SAFE_DIVIDE(diesel, LAG(diesel) OVER (ORDER BY week)) - 1 AS diesel_chg
  FROM pump
),
pump_vol AS (  -- spread of the last 8 weekly changes, in %
  SELECT
    week,
    petrol,
    diesel,
    100 * (STDDEV_SAMP(petrol_chg) OVER w8 + STDDEV_SAMP(diesel_chg) OVER w8) / 2 AS pump_vol_pct,
    COUNT(petrol_chg) OVER w8 AS pump_weeks
  FROM pump_changes
  WINDOW w8 AS (ORDER BY week ROWS BETWEEN 7 PRECEDING AND CURRENT ROW)
),
brent AS (  -- daily Brent, US dollars a barrel
  SELECT SAFE.PARSE_DATE('%Y-%m-%d', period) AS day, SAFE_CAST(value AS FLOAT64) AS usd
  FROM `fleet-fuel-advisor.raw_reference.eia_brent_daily`
  WHERE SAFE_CAST(value AS FLOAT64) > 0
),
brent_returns AS (
  SELECT day, usd, LN(usd / LAG(usd) OVER (ORDER BY day)) AS log_return
  FROM brent
),
brent_vol AS (  -- 20-trading-day realised volatility, annualised, in %
  SELECT
    day,
    usd,
    100 * SQRT(252) * STDDEV_SAMP(log_return) OVER w20 AS brent_vol_pct,
    COUNT(log_return) OVER w20 AS brent_days
  FROM brent_returns
  WINDOW w20 AS (ORDER BY day ROWS BETWEEN 19 PRECEDING AND CURRENT ROW)
),
brent_by_week AS (  -- the last trading day BEFORE each DESNZ Monday
  SELECT
    DATE_ADD(DATE_TRUNC(day, WEEK(MONDAY)), INTERVAL 7 DAY) AS week,
    ARRAY_AGG(STRUCT(usd, brent_vol_pct) ORDER BY day DESC LIMIT 1)[OFFSET(0)] AS last_day
  FROM brent_vol
  WHERE brent_days = 20
  GROUP BY week
),
joined AS (
  SELECT
    p.week,
    p.petrol AS petrol_ppl,
    p.diesel AS diesel_ppl,
    b.last_day.usd AS brent_usd,
    p.pump_vol_pct,
    b.last_day.brent_vol_pct
  FROM pump_vol AS p
  JOIN brent_by_week AS b USING (week)
  WHERE p.pump_weeks = 8
),
ranked AS (
  SELECT
    *,
    PERCENT_RANK() OVER (ORDER BY pump_vol_pct) AS pump_pctile,
    PERCENT_RANK() OVER (ORDER BY brent_vol_pct) AS brent_pctile
  FROM joined
)
SELECT
  week,
  petrol_ppl,
  diesel_ppl,
  brent_usd,
  ROUND(pump_vol_pct, 3) AS pump_vol_pct,
  ROUND(brent_vol_pct, 1) AS brent_vol_pct,
  ROUND(100 * pump_pctile, 1) AS pump_score,
  ROUND(100 * brent_pctile, 1) AS brent_score,
  ROUND(100 * (pump_pctile + brent_pctile) / 2, 1) AS fuel_volatility_index,
  CASE
    WHEN 100 * (pump_pctile + brent_pctile) / 2 < 34 THEN 'calm'
    WHEN 100 * (pump_pctile + brent_pctile) / 2 < 67 THEN 'normal'
    ELSE 'volatile'
  END AS band
FROM ranked;
