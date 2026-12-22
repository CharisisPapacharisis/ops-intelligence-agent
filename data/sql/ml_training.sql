-- Build the training table from frozen history and label each row using the next 30 minutes.
CREATE OR REPLACE TABLE `{project_id}.ops_live.ml_training_v1`
PARTITION BY DATE(prediction_timestamp)
CLUSTER BY split, region, channel AS
WITH split_boundaries AS (
    {split_boundaries}
),
observed_end AS (
    SELECT MAX(event_timestamp) AS last_event
    FROM `{project_id}.ops_eval_v1.transactions`
),
future_windows AS (
    SELECT m.*
    FROM `{project_id}.ops_eval_v1.metrics_15min` AS m
    CROSS JOIN observed_end AS bounds
    WHERE m.window_end <= bounds.last_event
      AND m.window_start >= TIMESTAMP '{warmup_end}'
      AND m.window_end <= TIMESTAMP '{test_end}'
      AND m.transaction_count > 0
      AND m.failed_count BETWEEN 0 AND m.transaction_count
)
SELECT
    f.prediction_timestamp,
    f.region,
    f.channel,
    {feature_columns},
    s.split,
    IF(
        first_window.failed_count + second_window.failed_count >= 3
        AND SAFE_DIVIDE(
            first_window.failed_count + second_window.failed_count,
            first_window.transaction_count + second_window.transaction_count
        ) >= 0.05,
        1,
        0
    ) AS incident_next_30m
FROM `{project_id}.ops_eval_v1.ml_features` AS f
JOIN split_boundaries AS s
    ON f.prediction_timestamp >= s.start_at
    AND f.prediction_timestamp < s.end_at
    -- Keep the complete label horizon inside its chronological split.
    AND TIMESTAMP_ADD(f.prediction_timestamp, INTERVAL 30 MINUTE) <= s.end_at
JOIN future_windows AS first_window
    ON first_window.region = f.region
    AND first_window.channel = f.channel
    AND first_window.window_start = f.prediction_timestamp
JOIN future_windows AS second_window
    ON second_window.region = f.region
    AND second_window.channel = f.channel
    AND second_window.window_start = TIMESTAMP_ADD(f.prediction_timestamp, INTERVAL 15 MINUTE)
WHERE f.baseline_failure_rate IS NOT NULL
  AND f.baseline_avg_latency_ms IS NOT NULL
  AND f.failure_rate_60m IS NOT NULL
  AND f.avg_latency_ms_60m IS NOT NULL
  -- Sparse horizons are ambiguous even when both windows are present.
  AND first_window.transaction_count + second_window.transaction_count >= 30;
