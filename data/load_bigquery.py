"""Load generated synthetic transactions into BigQuery."""

from __future__ import annotations

import argparse
import os
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import pandas as pd
from dotenv import load_dotenv
from google.cloud import bigquery

DEFAULT_INPUT_FILE = Path("data/generated/transactions.parquet")
ALLOWED_DATASET = "ops_live"
TRANSACTIONS_TABLE = "transactions"

TRANSACTIONS_SCHEMA: tuple[bigquery.SchemaField, ...] = (
    bigquery.SchemaField("transaction_id", "STRING", mode="REQUIRED"),
    bigquery.SchemaField("event_timestamp", "TIMESTAMP", mode="REQUIRED"),
    bigquery.SchemaField("merchant_id", "STRING", mode="REQUIRED"),
    bigquery.SchemaField("region", "STRING", mode="REQUIRED"),
    bigquery.SchemaField("channel", "STRING", mode="REQUIRED"),
    bigquery.SchemaField("amount", "FLOAT64", mode="REQUIRED"),
    bigquery.SchemaField("latency_ms", "INT64", mode="REQUIRED"),
    bigquery.SchemaField("is_failed", "BOOL", mode="REQUIRED"),
    bigquery.SchemaField("failure_reason", "STRING", mode="NULLABLE"),
)

_REQUIRED_COLUMNS: tuple[str, ...] = tuple(
    field.name for field in TRANSACTIONS_SCHEMA if field.mode == "REQUIRED"
)
_EXPECTED_COLUMNS: tuple[str, ...] = tuple(field.name for field in TRANSACTIONS_SCHEMA)


@dataclass(frozen=True)
class BigQueryLoadConfig:
    """Target BigQuery configuration for loading operational transactions."""

    project_id: str
    location: str
    dataset_id: str
    table_name: str = TRANSACTIONS_TABLE

    @property
    def table_id(self) -> str:
        """Fully qualified BigQuery table identifier."""
        return f"{self.project_id}.{self.dataset_id}.{self.table_name}"


def validate_target_dataset(dataset_id: str) -> None:
    """Allow loads only into ops_live and protect frozen evaluation datasets."""
    if dataset_id != ALLOWED_DATASET:
        raise ValueError(
            f"Refusing to write to BigQuery dataset {dataset_id!r}. "
            f"Only {ALLOWED_DATASET!r} is writable; evaluation datasets such as "
            "'ops_eval_v1' must never be modified directly."
        )


def load_config() -> BigQueryLoadConfig:
    """Load and validate BigQuery target configuration from environment variables."""
    load_dotenv()

    env_values = {
        "GOOGLE_CLOUD_PROJECT": os.getenv("GOOGLE_CLOUD_PROJECT", "").strip(),
        "BQ_LOCATION": os.getenv("BQ_LOCATION", "").strip(),
        "BQ_DATASET": os.getenv("BQ_DATASET", "").strip(),
    }
    missing = [name for name, value in env_values.items() if not value]
    if missing:
        raise ValueError(
            "Missing required environment variable(s): " + ", ".join(missing)
        )

    dataset_id = env_values["BQ_DATASET"]
    validate_target_dataset(dataset_id)

    return BigQueryLoadConfig(
        project_id=env_values["GOOGLE_CLOUD_PROJECT"],
        location=env_values["BQ_LOCATION"],
        dataset_id=dataset_id,
    )


def validate_transactions_df(df: pd.DataFrame) -> None:
    """Validate schema, non-emptiness, value constraints and unique transaction IDs."""
    if df.empty:
        raise ValueError("Cannot load an empty transactions DataFrame.")

    actual_columns = list(df.columns)
    missing_cols = [col for col in _EXPECTED_COLUMNS if col not in actual_columns]
    extra_cols = [col for col in actual_columns if col not in _EXPECTED_COLUMNS]
    if missing_cols or extra_cols:
        details: list[str] = []
        if missing_cols:
            details.append(f"missing={missing_cols}")
        if extra_cols:
            details.append(f"unexpected={extra_cols}")
        raise ValueError("Transactions schema mismatch: " + ", ".join(details))

    if actual_columns != list(_EXPECTED_COLUMNS):
        raise ValueError(
            f"Transactions columns must match order {list(_EXPECTED_COLUMNS)}, "
            f"got {actual_columns}."
        )

    null_required = [col for col in _REQUIRED_COLUMNS if df[col].isna().any()]
    if null_required:
        raise ValueError(
            "Required column(s) contain null values: " + ", ".join(null_required)
        )

    ts_dtype = df["event_timestamp"].dtype
    if not isinstance(ts_dtype, pd.DatetimeTZDtype) or str(ts_dtype.tz) != "UTC":
        raise ValueError(
            "Column 'event_timestamp' must have timezone-aware UTC datetime dtype."
        )

    for col in ("transaction_id", "merchant_id", "region", "channel"):
        if not pd.api.types.is_string_dtype(df[col]):
            raise ValueError(f"Column {col!r} must have string dtype.")

    if not pd.api.types.is_float_dtype(df["amount"]) or (df["amount"] <= 0).any():
        raise ValueError("Column 'amount' must be positive float64 values.")

    if (
        not pd.api.types.is_integer_dtype(df["latency_ms"])
        or (df["latency_ms"] <= 0).any()
    ):
        raise ValueError("Column 'latency_ms' must be positive integer values.")

    if not pd.api.types.is_bool_dtype(df["is_failed"]):
        raise ValueError("Column 'is_failed' must have boolean dtype.")

    non_null_reasons = df["failure_reason"].dropna()
    if not pd.api.types.is_string_dtype(df["failure_reason"]) and not all(
        isinstance(val, str) for val in non_null_reasons
    ):
        raise ValueError("Column 'failure_reason' must be nullable string values.")

    if not df["transaction_id"].is_unique:
        raise ValueError("Column 'transaction_id' contains duplicate values.")


def read_transactions_parquet(file_path: Path) -> pd.DataFrame:
    """Read and validate a Parquet file containing synthetic transactions."""
    if not file_path.is_file():
        raise FileNotFoundError(f"Input transactions file not found: {file_path}")

    df = pd.read_parquet(file_path)
    validate_transactions_df(df)
    return df


def build_load_job_config(append: bool = False) -> bigquery.LoadJobConfig:
    """Build BigQuery LoadJobConfig with schema, daily partitioning and clustering."""
    write_disposition = (
        bigquery.WriteDisposition.WRITE_APPEND
        if append
        else bigquery.WriteDisposition.WRITE_EMPTY
    )
    return bigquery.LoadJobConfig(
        schema=list(TRANSACTIONS_SCHEMA),
        time_partitioning=bigquery.TimePartitioning(
            type_=bigquery.TimePartitioningType.DAY,
            field="event_timestamp",
        ),
        clustering_fields=["region", "channel"],
        write_disposition=write_disposition,
    )


def prepare_dataframe_for_bigquery(df: pd.DataFrame) -> pd.DataFrame:
    """Normalize DataFrame types for BigQuery Parquet serialization."""
    prepared = df.copy()
    # BigQuery TIMESTAMP supports microsecond precision; floor ns timestamps to avoid Arrow cast errors.
    prepared["event_timestamp"] = (
        prepared["event_timestamp"].dt.floor("us").dt.as_unit("us")
    )
    return prepared


def load_transactions_to_bigquery(
    df: pd.DataFrame,
    config: BigQueryLoadConfig,
    *,
    append: bool = False,
    client: bigquery.Client | None = None,
) -> tuple[str, int]:
    """Load validated transactions into BigQuery and wait for job completion."""
    validate_target_dataset(config.dataset_id)
    validate_transactions_df(df)
    prepared_df = prepare_dataframe_for_bigquery(df)

    bq_client = client or bigquery.Client(
        project=config.project_id,
        location=config.location,
    )
    job_config = build_load_job_config(append=append)
    job = bq_client.load_table_from_dataframe(
        prepared_df,
        config.table_id,
        job_config=job_config,
        location=config.location,
    )
    job.result()

    loaded_rows = int(job.output_rows) if job.output_rows is not None else len(df)
    return str(job.job_id), loaded_rows


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for loading transactions into BigQuery."""
    parser = argparse.ArgumentParser(
        description="Load synthetic payment transactions into BigQuery ops_live.transactions."
    )
    parser.add_argument(
        "--file",
        type=Path,
        default=DEFAULT_INPUT_FILE,
        help=f"Path to input Parquet file (default: {DEFAULT_INPUT_FILE}).",
    )
    parser.add_argument(
        "--append",
        action="store_true",
        help="Append rows to an existing transactions table (uses WRITE_APPEND instead of WRITE_EMPTY).",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> None:
    """CLI entry point for BigQuery transaction ingestion."""
    args = parse_args(argv)
    config = load_config()
    df = read_transactions_parquet(args.file)
    job_id, loaded_rows = load_transactions_to_bigquery(
        df,
        config,
        append=args.append,
    )
    mode = "WRITE_APPEND" if args.append else "WRITE_EMPTY"
    print(
        f"Loaded {loaded_rows:,} rows into {config.table_id} ({mode}) | job_id={job_id}"
    )


if __name__ == "__main__":
    main()
