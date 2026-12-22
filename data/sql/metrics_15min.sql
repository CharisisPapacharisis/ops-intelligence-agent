-- Aggregate each payment segment into UTC buckets with an exclusive window end.
CREATE OR REPLACE VIEW
    `{project_id}.{dataset_id}.metrics_15min`
AS

SELECT
    TIMESTAMP_BUCKET(
        event_timestamp,
        INTERVAL 15 MINUTE
    ) AS window_start,

    TIMESTAMP_ADD(
        TIMESTAMP_BUCKET(
            event_timestamp,
            INTERVAL 15 MINUTE
        ),
        INTERVAL 15 MINUTE
    ) AS window_end,

    region,
    channel,

    COUNT(*) AS transaction_count,
    COUNTIF(is_failed) AS failed_count,

    SAFE_DIVIDE(
        COUNTIF(is_failed),
        COUNT(*)
    ) AS failure_rate,

    AVG(latency_ms) AS avg_latency_ms,

    APPROX_QUANTILES(
        latency_ms, 100
    )[OFFSET(95)] AS p95_latency_ms,

    SUM(amount) AS total_amount

FROM `{project_id}.{dataset_id}.transactions`

GROUP BY
    window_start,
    window_end,
    region,
    channel;