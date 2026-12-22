"""Deploy analytical BigQuery views from SQL definitions under data/sql."""

from __future__ import annotations

import argparse
import os
from collections.abc import Sequence
from pathlib import Path

from dotenv import load_dotenv
from google.cloud import bigquery

DEFAULT_DATASET = "ops_live"
ALLOWED_DATASETS: tuple[str, ...] = ("ops_live", "ops_eval_v1")
SQL_DIR = Path(__file__).resolve().parent / "sql"

# Dependency order: daily_metrics must be created before baseline_metrics.
VIEW_FILES: tuple[tuple[str, str], ...] = (
    ("metrics_15min", "metrics_15min.sql"),
    ("daily_metrics", "daily_metrics.sql"),
    ("baseline_metrics", "baseline_metrics.sql"),
)


def validate_dataset(dataset_id: str) -> str:
    """Ensure target dataset is one of the allowed BigQuery datasets."""
    if dataset_id not in ALLOWED_DATASETS:
        allowed = ", ".join(ALLOWED_DATASETS)
        raise ValueError(
            f"Unsupported dataset {dataset_id!r}. Allowed datasets: {allowed}."
        )
    return dataset_id


def load_env_config() -> tuple[str, str]:
    """Read GOOGLE_CLOUD_PROJECT and BQ_LOCATION from the environment."""
    load_dotenv()

    project_id = os.getenv("GOOGLE_CLOUD_PROJECT", "").strip()
    location = os.getenv("BQ_LOCATION", "").strip()

    missing = [
        name
        for name, value in (
            ("GOOGLE_CLOUD_PROJECT", project_id),
            ("BQ_LOCATION", location),
        )
        if not value
    ]
    if missing:
        raise ValueError(
            "Missing required environment variable(s): " + ", ".join(missing)
        )

    return project_id, location


def render_view_sql(sql_path: Path, project_id: str, dataset_id: str) -> str:
    """Read a view SQL template and substitute project_id and dataset_id."""
    if not sql_path.is_file():
        raise FileNotFoundError(f"SQL view file not found: {sql_path}")

    template = sql_path.read_text(encoding="utf-8")
    return template.format(project_id=project_id, dataset_id=dataset_id)


def load_rendered_views(
    project_id: str,
    dataset_id: str,
    sql_dir: Path = SQL_DIR,
) -> list[tuple[str, str]]:
    """Load and render all view definitions in dependency order."""
    validate_dataset(dataset_id)
    return [
        (view_name, render_view_sql(sql_dir / filename, project_id, dataset_id))
        for view_name, filename in VIEW_FILES
    ]


def deploy_views(
    project_id: str,
    location: str,
    dataset_id: str,
    *,
    dry_run: bool = False,
    sql_dir: Path = SQL_DIR,
    client: bigquery.Client | None = None,
) -> list[str]:
    """Deploy BigQuery views or print rendered SQL in dry-run mode."""
    rendered_views = load_rendered_views(project_id, dataset_id, sql_dir=sql_dir)
    deployed: list[str] = []

    if dry_run:
        for view_name, sql in rendered_views:
            full_name = f"{project_id}.{dataset_id}.{view_name}"
            print(f"-- {full_name}")
            print(sql.strip())
            print()
            deployed.append(full_name)
        return deployed

    bq_client = client or bigquery.Client(project=project_id, location=location)
    for view_name, sql in rendered_views:
        full_name = f"{project_id}.{dataset_id}.{view_name}"
        job = bq_client.query(sql, location=location)
        job.result()
        print(f"Deployed view: {full_name}")
        deployed.append(full_name)

    return deployed


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for deploying BigQuery views."""
    parser = argparse.ArgumentParser(
        description="Deploy analytical BigQuery views from data/sql."
    )
    parser.add_argument(
        "--dataset",
        default=DEFAULT_DATASET,
        help=f"Target BigQuery dataset ({', '.join(ALLOWED_DATASETS)}; default: {DEFAULT_DATASET}).",
    )
    parser.add_argument(
        "--dry-run",
        "--print-sql",
        action="store_true",
        dest="dry_run",
        help="Print rendered SQL without executing BigQuery DDL.",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> None:
    """CLI entry point for deploying BigQuery views."""
    args = parse_args(argv)
    validate_dataset(args.dataset)
    project_id, location = load_env_config()
    deploy_views(
        project_id=project_id,
        location=location,
        dataset_id=args.dataset,
        dry_run=args.dry_run,
    )


if __name__ == "__main__":
    main()
