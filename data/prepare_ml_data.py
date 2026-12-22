"""Build BigQuery ML views and export chronological train, validation, and test CSVs."""

from __future__ import annotations

import argparse
import os
import re
from collections.abc import Sequence
from pathlib import Path

from google.cloud import bigquery

from data.deploy_views import (
    ALLOWED_DATASETS,
    SQL_DIR,
    load_env_config,
    render_view_sql,
    validate_dataset,
)

IDENTIFIERS = ("prediction_timestamp", "region", "channel")
MODEL_V1_FEATURES = (
    "transaction_count_15m",
    "failure_rate_15m",
    "avg_latency_ms_15m",
    "p95_latency_ms_15m",
    "baseline_failure_rate",
    "baseline_avg_latency_ms",
)
MODEL_V2_FEATURES = MODEL_V1_FEATURES + (
    "failure_rate_60m",
    "avg_latency_ms_60m",
    "failure_rate_ratio",
    "latency_ratio",
)
LABEL = "incident_next_30m"
SPLITS = (
    ("train", "2026-10-08", "2026-10-22"),
    ("validation", "2026-10-22", "2026-10-26"),
    ("test", "2026-10-26", "2026-10-31"),
)
EXPORT_COLUMNS = IDENTIFIERS + MODEL_V2_FEATURES + ("split", LABEL)
OUTPUT_DIR = Path("data/generated/ml")
MAX_BYTES_BILLED = 2 * 1024**3
QUERY_TIMEOUT_SECONDS = 120


def render_features_sql(project_id: str, dataset_id: str) -> str:
    """Render the feature view definition for a supported dataset."""
    validate_dataset(dataset_id)
    return render_view_sql(SQL_DIR / "ml_features.sql", project_id, dataset_id)


def render_training_sql(project_id: str) -> str:
    """Render the frozen-data training table and its split boundaries."""
    boundaries = "\n    UNION ALL\n    ".join(
        f"SELECT '{split}' AS split, TIMESTAMP '{start}' AS start_at, "
        f"TIMESTAMP '{end}' AS end_at"
        for split, start, end in SPLITS
    )
    return (
        (SQL_DIR / "ml_training.sql")
        .read_text(encoding="utf-8")
        .format(
            project_id=project_id,
            split_boundaries=boundaries,
            warmup_end=SPLITS[0][1],
            test_end=SPLITS[-1][2],
            feature_columns=",\n    ".join(
                f"f.{column}" for column in MODEL_V2_FEATURES
            ),
        )
    )


def run_query(
    client: bigquery.Client, sql: str, location: str
) -> bigquery.table.RowIterator:
    """Run SQL with byte and time limits and return the completed result."""
    config = bigquery.QueryJobConfig(
        maximum_bytes_billed=MAX_BYTES_BILLED,
        job_timeout_ms=QUERY_TIMEOUT_SECONDS * 1000,
    )
    return client.query(sql, location=location, job_config=config).result(
        timeout=QUERY_TIMEOUT_SECONDS
    )


def split_query(project_id: str, split: str, start: str, end: str) -> str:
    """Select one split without crossing its time or label-horizon boundaries."""
    columns = ", ".join(EXPORT_COLUMNS)
    return (
        f"SELECT {columns}\n"
        f"FROM `{project_id}.ops_live.ml_training_v1`\n"
        f"WHERE split = '{split}'\n"
        f"  AND prediction_timestamp >= TIMESTAMP '{start}'\n"
        f"  AND prediction_timestamp < TIMESTAMP '{end}'\n"
        f"  AND TIMESTAMP_ADD(prediction_timestamp, INTERVAL 30 MINUTE) <= TIMESTAMP '{end}'\n"
        "ORDER BY prediction_timestamp, region, channel"
    )


def report_splits(
    client: bigquery.Client,
    project_id: str,
    location: str,
    *,
    export: bool,
    output_dir: Path = OUTPUT_DIR,
) -> None:
    """Print class balance and data quality counts and optionally export CSVs."""
    import pandas as pd

    if export:
        output_dir.mkdir(parents=True, exist_ok=True)
    for split, start, end in SPLITS:
        rows = run_query(client, split_query(project_id, split, start, end), location)
        frame = pd.DataFrame.from_records(
            (dict(row.items()) for row in rows), columns=EXPORT_COLUMNS
        )
        classes = frame[LABEL].value_counts().reindex([0, 1], fill_value=0)
        missing = frame[list(MODEL_V2_FEATURES)].isna().sum()
        duplicates = frame.duplicated(list(IDENTIFIERS)).sum()
        print(
            f"{split}: rows={len(frame)}, class_0={classes[0]}, class_1={classes[1]}, "
            f"duplicate_observations={duplicates}, missing_features={missing[missing > 0].to_dict()}"
        )
        if export:
            path = output_dir / f"{split}.csv"
            frame.to_csv(path, index=False)
            print(f"CSV: {path}")


def main(argv: Sequence[str] | None = None) -> None:
    """Prepare BigQuery objects, preview SQL, or report and export splits."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--prepare",
        action="store_true",
        help="Create both views and the training table",
    )
    parser.add_argument(
        "--export", action="store_true", help="Write local CSVs and print statistics"
    )
    parser.add_argument(
        "--stats", action="store_true", help="Print statistics for the training table"
    )
    parser.add_argument(
        "--dry-run",
        "--print-sql",
        action="store_true",
        help="Print SQL without cloud calls",
    )
    args = parser.parse_args(argv)
    if not (args.prepare or args.export or args.stats or args.dry_run):
        parser.error("Choose --prepare, --export, --stats or --dry-run.")

    try:
        project_id, location = load_env_config()
        if not re.fullmatch(r"[a-z][a-z0-9-]*", project_id):
            raise ValueError("Invalid GOOGLE_CLOUD_PROJECT.")
    except ValueError as exc:
        parser.error(str(exc))

    # Read the configured artifact bucket for context. Exports are local.
    bucket = os.getenv("GCS_BUCKET", "").strip()
    if bucket and args.export:
        print(f"Configured artifact bucket: {bucket}. CSV output is local.")

    statements = []
    if args.prepare or (args.dry_run and not (args.export or args.stats)):
        statements = [
            render_features_sql(project_id, dataset) for dataset in ALLOWED_DATASETS
        ]
        statements.append(render_training_sql(project_id))
    if args.dry_run:
        if args.export or args.stats:
            statements.extend(split_query(project_id, *split) for split in SPLITS)
        print("\n\n".join(statements))
        return

    client = bigquery.Client(project=project_id, location=location)
    for sql in statements:
        run_query(client, sql, location)
    if statements:
        print("Prepared both ml_features views and ops_live.ml_training_v1.")
    if args.export or args.stats:
        report_splits(client, project_id, location, export=args.export)


if __name__ == "__main__":
    main()
