"""Read bounded payment metrics and historical baselines from BigQuery."""

import math
import re
from datetime import timedelta
from itertools import product

from dotenv import load_dotenv
from google.cloud import bigquery

from agent.operational_config import dataset_and_timestamp
from ml.predict import CLOUD_ERRORS, required_env, utc_timestamp

REGIONS = ("northern_europe", "western_europe", "southern_europe")
CHANNELS = ("card", "bank_transfer", "digital_wallet")
WINDOW = timedelta(minutes=15)
LOOKBACKS = (15, 30, 60, 120)


def _read_windows(project, dataset, location, start, end, region, channel, max_bytes):
    """Query complete UTC buckets and a baseline preceding the analysis window."""
    sql = f"""
        WITH daily_coverage AS (
            SELECT region, channel, DATE(window_start) AS metric_date,
                   COUNT(*) AS available_windows
            FROM `{project}.{dataset}.metrics_15min`
            WHERE window_start >= TIMESTAMP_SUB(TIMESTAMP(DATE(@window_start)), INTERVAL 7 DAY)
              AND window_end <= TIMESTAMP(DATE(@window_start))
              AND (@region = 'all' OR region = @region)
              AND (@channel = 'all' OR channel = @channel)
              AND transaction_count > 0
              AND failed_count BETWEEN 0 AND transaction_count
              AND avg_latency_ms IS NOT NULL
            GROUP BY region, channel, metric_date
        ),
        coverage AS (
            SELECT region, channel, COUNTIF(available_windows = 96) AS complete_baseline_days
            FROM daily_coverage
            GROUP BY region, channel
        )
        SELECT m.region, m.channel, m.window_start, m.window_end,
               m.transaction_count, m.failed_count, m.avg_latency_ms,
               b.baseline_days, b.baseline_transaction_count,
               b.baseline_failure_rate, b.baseline_avg_latency_ms,
               c.complete_baseline_days
        FROM `{project}.{dataset}.metrics_15min` AS m
        LEFT JOIN `{project}.{dataset}.baseline_metrics` AS b
          ON b.region = m.region AND b.channel = m.channel
          AND b.metric_date = DATE(@window_start)
        LEFT JOIN coverage AS c ON c.region = m.region AND c.channel = m.channel
        WHERE m.window_start >= @window_start AND m.window_end <= @window_end
          AND (@region = 'all' OR m.region = @region)
          AND (@channel = 'all' OR m.channel = @channel)
        ORDER BY m.region, m.channel, m.window_start
    """
    config = bigquery.QueryJobConfig(
        maximum_bytes_billed=max_bytes,
        query_parameters=[
            bigquery.ScalarQueryParameter("window_start", "TIMESTAMP", start),
            bigquery.ScalarQueryParameter("window_end", "TIMESTAMP", end),
            bigquery.ScalarQueryParameter("region", "STRING", region),
            bigquery.ScalarQueryParameter("channel", "STRING", channel),
        ],
    )
    client = bigquery.Client(project=project, location=location)
    return list(
        client.query(sql, location=location, job_config=config).result(timeout=60)
    )


def _ratio(numerator: float | None, denominator: float | None) -> float | None:
    """Divide observed values when the denominator is positive."""
    if numerator is None or denominator is None or denominator <= 0:
        return None
    return numerator / denominator


def _valid_latency(value: float | None) -> bool:
    return value is not None and math.isfinite(value) and value >= 0


def _summarize_segment(region, channel, rows, expected):
    """Summarize observed transactions and retain missing bucket information."""
    expected_starts = set(expected)
    windows = {
        row["window_start"]: row
        for row in rows
        if row["window_start"] in expected_starts
        and row["window_end"] == row["window_start"] + WINDOW
        and row["transaction_count"] is not None
        and row["transaction_count"] >= 0
        and row["failed_count"] is not None
        and 0 <= row["failed_count"] <= row["transaction_count"]
        and (row["transaction_count"] == 0 or _valid_latency(row["avg_latency_ms"]))
    }
    observed = [windows[start] for start in expected if start in windows]
    missing = [start.isoformat() for start in expected if start not in windows]
    first = observed[0] if observed else None
    last = observed[-1] if observed else None
    transaction_count = (
        sum(row["transaction_count"] for row in observed) if observed else None
    )
    failed_count = sum(row["failed_count"] for row in observed) if observed else None
    failure_rate = _ratio(failed_count, transaction_count)
    weighted_latency = _ratio(
        sum(
            row["avg_latency_ms"] * row["transaction_count"]
            for row in observed
            if row["transaction_count"]
        ),
        transaction_count,
    )

    baseline_days = first["complete_baseline_days"] if first else None
    baseline_failure_rate = first["baseline_failure_rate"] if first else None
    baseline_latency = first["baseline_avg_latency_ms"] if first else None
    baseline_available = bool(
        first
        and baseline_days == 7
        and first["baseline_days"] == 7
        and (first["baseline_transaction_count"] or 0) > 0
        and baseline_failure_rate is not None
        and 0 <= baseline_failure_rate <= 1
        and _valid_latency(baseline_latency)
    )
    if not baseline_available:
        baseline_failure_rate = baseline_latency = None

    reasons = []
    if not observed:
        reasons.append("no_operational_data")
    elif missing:
        reasons.append("missing_or_invalid_windows")
    if observed and transaction_count == 0:
        reasons.append("no_transactions")
    if not baseline_available:
        reasons.append("missing_or_incomplete_baseline")
    return {
        "status": "insufficient_data" if reasons else "ok",
        "region": region,
        "channel": channel,
        "window_start": expected[0].isoformat(),
        "window_end": (expected[-1] + WINDOW).isoformat(),
        "observation_start": first["window_start"].isoformat() if first else None,
        "observation_end": last["window_end"].isoformat() if last else None,
        "transaction_count": transaction_count,
        "failed_count": failed_count,
        "failure_rate": failure_rate,
        "baseline_failure_rate": baseline_failure_rate,
        "failure_rate_ratio": _ratio(failure_rate, baseline_failure_rate),
        "weighted_avg_latency_ms": weighted_latency,
        "baseline_avg_latency_ms": baseline_latency,
        "latency_ratio": _ratio(weighted_latency, baseline_latency),
        "expected_windows": len(expected),
        "available_windows": len(observed),
        "data_completeness": {
            "operational_windows_complete": not missing,
            "missing_or_invalid_window_starts": missing,
            "baseline_date": expected[0].date().isoformat(),
            "complete_baseline_days": baseline_days,
            "baseline_available": baseline_available,
            "reasons": reasons,
        },
        "observations": [
            {
                "window_start": row["window_start"].isoformat(),
                "window_end": row["window_end"].isoformat(),
                "transaction_count": row["transaction_count"],
                "failed_count": row["failed_count"],
                "failure_rate": _ratio(row["failed_count"], row["transaction_count"]),
                "avg_latency_ms": row["avg_latency_ms"]
                if row["transaction_count"]
                else None,
            }
            for row in observed
        ],
    }


def query_ops_data(
    region: str,
    channel: str,
    lookback_minutes: int = 60,
    as_of: str | None = None,
) -> dict:
    """Get read-only payment metrics by region and channel for complete UTC windows.

    Args:
        region: northern_europe, western_europe, southern_europe, or all.
        channel: card, bank_transfer, digital_wallet, or all.
        lookback_minutes: One of 15, 30, 60, or 120 minutes.
        as_of: ISO 8601 timestamp with timezone. Defaults to the configured
            operational or evaluation time based on the configured mode and dataset.

    Returns:
        Per-segment metrics and historical baselines, with explicit coverage
        and structured errors. Failure rates are fractions. Metrics for an
        incomplete interval describe only the observed windows.
    """
    if region not in (*REGIONS, "all") or channel not in (*CHANNELS, "all"):
        return {
            "status": "error",
            "error": {
                "code": "unsupported_segment",
                "message": "Use a supported region and channel or all.",
            },
        }
    if type(lookback_minutes) is not int or lookback_minutes not in LOOKBACKS:
        return {
            "status": "error",
            "error": {
                "code": "invalid_lookback",
                "message": "lookback_minutes must be 15, 30, 60, or 120.",
            },
        }

    load_dotenv()
    try:
        dataset, timestamp = dataset_and_timestamp(as_of)
        project = required_env("GOOGLE_CLOUD_PROJECT")
        location = required_env("BQ_LOCATION")
        max_bytes = int(required_env("BQ_MAX_BYTES_BILLED"))
        if not re.fullmatch(r"[a-z][a-z0-9-]*", project) or max_bytes <= 0:
            raise ValueError
    except ValueError:
        return {
            "status": "error",
            "error": {
                "code": "invalid_configuration",
                "message": "Check the BigQuery configuration, dataset, and configured as-of timestamp.",
            },
        }
    try:
        requested = utc_timestamp(timestamp)
        end = requested.replace(
            minute=requested.minute // 15 * 15, second=0, microsecond=0
        )
        start = end - timedelta(minutes=lookback_minutes)
        start - timedelta(days=7)  # Ensure the baseline window is representable.
    except (ValueError, OverflowError):
        return {
            "status": "error",
            "error": {
                "code": "invalid_timestamp",
                "message": "Use a timezone-aware ISO 8601 as-of timestamp.",
            },
        }

    try:
        rows = _read_windows(
            project, dataset, location, start, end, region, channel, max_bytes
        )
    except CLOUD_ERRORS:
        return {
            "status": "error",
            "error": {
                "code": "bigquery_query_failed",
                "message": "BigQuery could not retrieve operational metrics. Check access, location, and the query byte limit.",
            },
        }

    expected = [start + index * WINDOW for index in range(lookback_minutes // 15)]
    source = {"dataset": dataset, "views": ["metrics_15min", "baseline_metrics"]}
    segments = []
    for selected_region, selected_channel in product(
        REGIONS if region == "all" else (region,),
        CHANNELS if channel == "all" else (channel,),
    ):
        segment_rows = [
            row
            for row in rows
            if (row["region"], row["channel"]) == (selected_region, selected_channel)
        ]
        segments.append(
            {
                **_summarize_segment(
                    selected_region, selected_channel, segment_rows, expected
                ),
                "source": source,
            }
        )
    return {
        "status": "ok"
        if all(segment["status"] == "ok" for segment in segments)
        else "insufficient_data",
        "as_of": requested.isoformat(),
        "window_start": start.isoformat(),
        "window_end": end.isoformat(),
        "source": source,
        "segments": segments,
    }
