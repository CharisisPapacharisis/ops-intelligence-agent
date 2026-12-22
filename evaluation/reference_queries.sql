-- Independent operational reference against the frozen transactions snapshot.
-- @search selects eligible historical hours before the training split cutoff.
WITH candidates AS (
  SELECT endpoint AS window_end,
         TIMESTAMP_SUB(endpoint, INTERVAL @minutes MINUTE) AS window_start
  FROM UNNEST(IF(@search,
    GENERATE_TIMESTAMP_ARRAY(TIMESTAMP '2026-10-09 00:00:00+00', @end, INTERVAL 15 MINUTE),
    [@end])) AS endpoint
), buckets AS (
  SELECT region, channel, TIMESTAMP_BUCKET(event_timestamp, INTERVAL 15 MINUTE) AS bucket,
         COUNT(*) AS n, COUNTIF(is_failed) AS failed, SUM(latency_ms) AS latency,
         COUNT(latency_ms) AS latency_count
  FROM `{project}.{dataset}.transactions`
  WHERE event_timestamp >= TIMESTAMP_SUB(
    TIMESTAMP(DATE(IF(@search, TIMESTAMP '2026-10-08 23:00:00+00',
      TIMESTAMP_SUB(@end, INTERVAL @minutes MINUTE)))), INTERVAL 7 DAY)
    AND event_timestamp < @end
    AND (@region = 'all' OR region = @region)
    AND (@channel = 'all' OR channel = @channel)
  GROUP BY region, channel, bucket
  HAVING COUNT(*) = COUNT(latency_ms)
), days AS (
  SELECT region, channel, DATE(bucket) AS day, SUM(n) AS n,
         SUM(failed) AS failed, SUM(latency) AS latency
  FROM buckets
  GROUP BY region, channel, day
  HAVING COUNT(*) = 96
), baseline_dates AS (
  SELECT DISTINCT DATE(window_start) AS baseline_day FROM candidates
), baselines AS (
  SELECT region, channel, baseline_day,
         SAFE_DIVIDE(SUM(failed), SUM(n)) AS baseline_failure_rate,
         SAFE_DIVIDE(SUM(latency), SUM(n)) AS baseline_avg_latency_ms
  FROM baseline_dates
  JOIN days ON day BETWEEN DATE_SUB(baseline_day, INTERVAL 7 DAY)
                       AND DATE_SUB(baseline_day, INTERVAL 1 DAY)
  GROUP BY region, channel, baseline_day
  HAVING COUNT(*) = 7
), measured AS (
  SELECT region, channel, window_start, window_end, SUM(n) AS transaction_count,
         SUM(failed) AS failed_count, SAFE_DIVIDE(SUM(failed), SUM(n)) AS failure_rate,
         SAFE_DIVIDE(SUM(latency), SUM(latency_count)) AS avg_latency_ms,
         ARRAY_AGG(SAFE_DIVIDE(failed, n) ORDER BY bucket) AS bucket_rates
  FROM candidates
  JOIN buckets ON bucket >= window_start AND bucket < window_end
  GROUP BY region, channel, window_start, window_end
  HAVING COUNT(*) = DIV(@minutes, 15)
), compared AS (
  SELECT measured.*, baseline_failure_rate, baseline_avg_latency_ms,
         SAFE_DIVIDE(failure_rate, NULLIF(baseline_failure_rate, 0)) AS failure_rate_ratio,
         SAFE_DIVIDE(avg_latency_ms, NULLIF(baseline_avg_latency_ms, 0)) AS latency_ratio
  FROM measured JOIN baselines USING (region, channel)
  WHERE baseline_day = DATE(window_start)
), classified AS (
  SELECT *,
    CASE
      WHEN @minutes != 60 OR baseline_failure_rate <= 0 THEN NULL
      WHEN transaction_count >= 100 AND failure_rate >= 0.10 AND failure_rate_ratio >= 3
        AND EXISTS (SELECT 1 FROM UNNEST(bucket_rates) AS rate WITH OFFSET AS i
          WHERE rate >= GREATEST(0.10, 3 * baseline_failure_rate)
          AND bucket_rates[SAFE_OFFSET(i + 1)] >= GREATEST(0.10, 3 * baseline_failure_rate)) THEN 'P1'
      WHEN transaction_count >= 50 AND failure_rate >= 0.05 AND failure_rate_ratio >= 2
        AND EXISTS (SELECT 1 FROM UNNEST(bucket_rates) AS rate WITH OFFSET AS i
          WHERE rate >= GREATEST(0.05, 2 * baseline_failure_rate)
          AND bucket_rates[SAFE_OFFSET(i + 1)] >= GREATEST(0.05, 2 * baseline_failure_rate)) THEN 'P2'
    END AS severity
  FROM compared
)
SELECT *
FROM classified
WHERE NOT @search OR severity IS NOT NULL
ORDER BY window_end, region, channel
LIMIT 9;
