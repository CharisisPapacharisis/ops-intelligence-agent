-- Build features available at each prediction timestamp from current and historical windows.
CREATE OR REPLACE VIEW `{project_id}.{dataset_id}.ml_features` AS
WITH observed_bounds AS (
    SELECT MIN(event_timestamp) AS first_event, MAX(event_timestamp) AS last_event
    FROM `{project_id}.{dataset_id}.transactions`
),
complete_windows AS (
    -- Without an ingestion watermark, conservatively discard edge buckets.
    SELECT m.*
    FROM `{project_id}.{dataset_id}.metrics_15min` AS m
    CROSS JOIN observed_bounds AS bounds
    WHERE m.window_start >= bounds.first_event
      AND m.window_end <= bounds.last_event
      AND m.transaction_count > 0
      AND m.failed_count BETWEEN 0 AND m.transaction_count
      AND m.avg_latency_ms IS NOT NULL
      AND m.p95_latency_ms IS NOT NULL
),
daily_coverage AS (
    SELECT DATE(window_start) AS metric_date, region, channel, COUNT(*) AS windows_observed
    FROM complete_windows
    GROUP BY metric_date, region, channel
),
baseline_coverage AS (
    SELECT
        metric_date,
        region,
        channel,
        COUNTIF(windows_observed = 96) OVER (
            PARTITION BY region, channel
            ORDER BY UNIX_DATE(metric_date)
            RANGE BETWEEN 7 PRECEDING AND 1 PRECEDING
        ) AS complete_baseline_days
    FROM daily_coverage
),
rolling AS (
    SELECT
        *,
        COUNT(*) OVER trailing_hour AS windows_in_hour,
        SUM(transaction_count) OVER trailing_hour AS hour_transactions,
        SUM(failed_count) OVER trailing_hour AS hour_failures,
        SUM(avg_latency_ms * transaction_count) OVER trailing_hour AS hour_latency_sum
    FROM complete_windows
    -- Four adjacent quarter-hour windows have end times spanning 45 minutes.
    WINDOW trailing_hour AS (
        PARTITION BY region, channel
        ORDER BY UNIX_SECONDS(window_end)
        RANGE BETWEEN 2700 PRECEDING AND CURRENT ROW
    )
)
SELECT
    r.window_end AS prediction_timestamp,
    r.region,
    r.channel,
    r.transaction_count AS transaction_count_15m,
    SAFE_DIVIDE(r.failed_count, r.transaction_count) AS failure_rate_15m,
    r.avg_latency_ms AS avg_latency_ms_15m,
    r.p95_latency_ms AS p95_latency_ms_15m,
    b.baseline_failure_rate,
    b.baseline_avg_latency_ms,
    IF(r.windows_in_hour = 4, SAFE_DIVIDE(r.hour_failures, r.hour_transactions), NULL)
        AS failure_rate_60m,
    IF(r.windows_in_hour = 4, SAFE_DIVIDE(r.hour_latency_sum, r.hour_transactions), NULL)
        AS avg_latency_ms_60m,
    SAFE_DIVIDE(
        SAFE_DIVIDE(r.failed_count, r.transaction_count),
        IF(b.baseline_failure_rate > 0, b.baseline_failure_rate, NULL)
    ) AS failure_rate_ratio,
    SAFE_DIVIDE(r.avg_latency_ms, IF(b.baseline_avg_latency_ms > 0, b.baseline_avg_latency_ms, NULL))
        AS latency_ratio
FROM rolling AS r
LEFT JOIN baseline_coverage AS coverage
    ON coverage.metric_date = DATE(r.window_start)
    AND coverage.region = r.region
    AND coverage.channel = r.channel
LEFT JOIN `{project_id}.{dataset_id}.baseline_metrics` AS b
    ON b.metric_date = coverage.metric_date
    AND b.region = r.region
    AND b.channel = r.channel
    AND coverage.complete_baseline_days = 7
    AND b.baseline_days = 7
    AND b.baseline_transaction_count > 0
    AND b.baseline_failure_rate BETWEEN 0 AND 1
    AND b.baseline_avg_latency_ms > 0;
