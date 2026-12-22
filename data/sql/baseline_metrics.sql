-- Use the seven prior calendar dates and weight both rates and latency by transaction count.
CREATE OR REPLACE VIEW
    `{project_id}.{dataset_id}.baseline_metrics`
AS

WITH rolling_baseline AS (

    SELECT
        metric_date,
        region,
        channel,

        COUNT(*) OVER historical_window
            AS baseline_days,

        SUM(transaction_count) OVER historical_window
            AS baseline_transaction_count,

        SUM(failed_count) OVER historical_window
            AS baseline_failed_count,

        SUM(
            avg_latency_ms * transaction_count
        ) OVER historical_window
            AS baseline_latency_sum

    FROM `{project_id}.{dataset_id}.daily_metrics`

    WINDOW historical_window AS (
        PARTITION BY region, channel
        ORDER BY UNIX_DATE(metric_date)
        RANGE BETWEEN 7 PRECEDING AND 1 PRECEDING
    )
)

SELECT
    metric_date,
    region,
    channel,
    baseline_days,
    baseline_transaction_count,

    SAFE_DIVIDE(
        baseline_failed_count,
        baseline_transaction_count
    ) AS baseline_failure_rate,

    SAFE_DIVIDE(
        baseline_latency_sum,
        baseline_transaction_count
    ) AS baseline_avg_latency_ms

FROM rolling_baseline;