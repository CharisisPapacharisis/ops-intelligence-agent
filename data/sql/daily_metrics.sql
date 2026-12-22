-- Summarize each UTC day by payment segment for the rolling historical baseline.
CREATE OR REPLACE VIEW
    `{project_id}.{dataset_id}.daily_metrics`
AS

SELECT
    DATE(event_timestamp) AS metric_date,
    region,
    channel,

    COUNT(*) AS transaction_count,

    COUNTIF(is_failed) AS failed_count,

    SAFE_DIVIDE(
        COUNTIF(is_failed),
        COUNT(*)
    ) AS failure_rate,

    AVG(latency_ms) AS avg_latency_ms

FROM `{project_id}.{dataset_id}.transactions`

GROUP BY
    metric_date,
    region,
    channel;