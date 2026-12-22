"""Check transaction schema conversion and write safeguards without calling BigQuery."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pandas as pd
import pytest
from google.cloud import bigquery
from google.cloud.bigquery import _pandas_helpers

from data.generate_data import generate_transactions
from data.load_bigquery import (
    DEFAULT_INPUT_FILE,
    TRANSACTIONS_SCHEMA,
    BigQueryLoadConfig,
    build_load_job_config,
    load_config,
    load_transactions_to_bigquery,
    main,
    parse_args,
    prepare_dataframe_for_bigquery,
    read_transactions_parquet,
    validate_transactions_df,
)


def _sample_df(rows: int = 50) -> pd.DataFrame:
    return generate_transactions(
        start="2026-10-01T00:00:00Z",
        end="2026-10-02T00:00:00Z",
        transaction_count=rows,
        seed=42,
    )


def test_load_config_reads_env_vars(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr("data.load_bigquery.load_dotenv", lambda: False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "demo-project")
    monkeypatch.setenv("BQ_LOCATION", "europe-west1")
    monkeypatch.setenv("BQ_DATASET", "ops_live")

    config = load_config()
    assert config == BigQueryLoadConfig(
        project_id="demo-project",
        location="europe-west1",
        dataset_id="ops_live",
    )
    assert config.table_id == "demo-project.ops_live.transactions"


@pytest.mark.parametrize(
    "missing_var",
    ["GOOGLE_CLOUD_PROJECT", "BQ_LOCATION", "BQ_DATASET"],
)
def test_load_config_missing_env_var_raises(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, missing_var: str
) -> None:
    monkeypatch.setattr("data.load_bigquery.load_dotenv", lambda: False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "demo-project")
    monkeypatch.setenv("BQ_LOCATION", "europe-west1")
    monkeypatch.setenv("BQ_DATASET", "ops_live")
    monkeypatch.delenv(missing_var, raising=False)

    with pytest.raises(ValueError, match=missing_var):
        load_config()


@pytest.mark.parametrize("dataset", ["ops_eval_v1", "other_dataset"])
def test_load_config_rejects_non_live_dataset(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, dataset: str
) -> None:
    monkeypatch.setattr("data.load_bigquery.load_dotenv", lambda: False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "demo-project")
    monkeypatch.setenv("BQ_LOCATION", "europe-west1")
    monkeypatch.setenv("BQ_DATASET", dataset)

    with pytest.raises(ValueError, match="ops_live"):
        load_config()


def test_read_transactions_parquet_missing_file_raises(tmp_path: Path) -> None:
    missing = tmp_path / "missing.parquet"
    with pytest.raises(FileNotFoundError, match="missing.parquet"):
        read_transactions_parquet(missing)


def test_validate_transactions_df_rejects_empty_and_invalid_rows() -> None:
    df = _sample_df()
    validate_transactions_df(df)

    with pytest.raises(ValueError, match="empty"):
        validate_transactions_df(df.iloc[0:0])

    with pytest.raises(ValueError, match="missing="):
        validate_transactions_df(df.drop(columns=["amount"]))

    with pytest.raises(ValueError, match="unexpected="):
        validate_transactions_df(df.assign(extra_col=1))

    dup_df = pd.concat([df.iloc[:1], df], ignore_index=True)
    with pytest.raises(ValueError, match="duplicate"):
        validate_transactions_df(dup_df)

    naive_df = df.copy()
    naive_df["event_timestamp"] = naive_df["event_timestamp"].dt.tz_localize(None)
    with pytest.raises(ValueError, match="UTC"):
        validate_transactions_df(naive_df)


def test_build_load_job_config_schema_partitioning_clustering_and_disposition() -> None:
    initial_cfg = build_load_job_config(append=False)
    assert [f.name for f in initial_cfg.schema] == [f.name for f in TRANSACTIONS_SCHEMA]
    assert initial_cfg.time_partitioning.type_ == bigquery.TimePartitioningType.DAY
    assert initial_cfg.time_partitioning.field == "event_timestamp"
    assert initial_cfg.clustering_fields == ["region", "channel"]
    assert initial_cfg.write_disposition == bigquery.WriteDisposition.WRITE_EMPTY

    append_cfg = build_load_job_config(append=True)
    assert append_cfg.write_disposition == bigquery.WriteDisposition.WRITE_APPEND


def test_parse_args_defaults_and_append_file() -> None:
    default_args = parse_args([])
    assert default_args.file == DEFAULT_INPUT_FILE
    assert default_args.append is False

    custom_args = parse_args(["--file", "custom.parquet", "--append"])
    assert custom_args.file == Path("custom.parquet")
    assert custom_args.append is True


def test_load_transactions_to_bigquery_mocks_client_and_waits() -> None:
    df = _sample_df(30)
    config = BigQueryLoadConfig(
        project_id="demo-project",
        location="europe-west1",
        dataset_id="ops_live",
    )

    mock_job = MagicMock()
    mock_job.job_id = "job-123"
    mock_job.output_rows = 30
    mock_client = MagicMock()
    mock_client.load_table_from_dataframe.return_value = mock_job

    job_id, loaded_rows = load_transactions_to_bigquery(
        df, config, append=False, client=mock_client
    )

    assert job_id == "job-123"
    assert loaded_rows == 30
    mock_client.load_table_from_dataframe.assert_called_once()
    args, kwargs = mock_client.load_table_from_dataframe.call_args
    assert str(args[0]["event_timestamp"].dtype) == "datetime64[us, UTC]"
    assert kwargs["location"] == "europe-west1"
    assert (
        kwargs["job_config"].write_disposition == bigquery.WriteDisposition.WRITE_EMPTY
    )
    mock_job.result.assert_called_once_with()


def test_load_transactions_to_bigquery_blocks_eval_dataset() -> None:
    df = _sample_df(10)
    bad_config = BigQueryLoadConfig(
        project_id="demo-project",
        location="europe-west1",
        dataset_id="ops_eval_v1",
    )
    mock_client = MagicMock()

    with pytest.raises(ValueError, match="ops_live"):
        load_transactions_to_bigquery(df, bad_config, client=mock_client)
    mock_client.load_table_from_dataframe.assert_not_called()


def test_main_loads_parquet_and_prints_summary(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    df = _sample_df(25)
    parquet_path = tmp_path / "batch.parquet"
    df.to_parquet(parquet_path, index=False)

    monkeypatch.setattr("data.load_bigquery.load_dotenv", lambda: False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "demo-project")
    monkeypatch.setenv("BQ_LOCATION", "europe-west1")
    monkeypatch.setenv("BQ_DATASET", "ops_live")

    mock_job = MagicMock()
    mock_job.job_id = "job-append-456"
    mock_job.output_rows = 25
    mock_client = MagicMock()
    mock_client.load_table_from_dataframe.return_value = mock_job
    monkeypatch.setattr(
        "data.load_bigquery.bigquery.Client",
        MagicMock(return_value=mock_client),
    )

    main(["--file", str(parquet_path), "--append"])

    captured = capsys.readouterr()
    assert "job-append-456" in captured.out
    assert "25" in captured.out
    assert "WRITE_APPEND" in captured.out
    _, kwargs = mock_client.load_table_from_dataframe.call_args
    assert (
        kwargs["job_config"].write_disposition == bigquery.WriteDisposition.WRITE_APPEND
    )


def test_prepare_dataframe_for_bigquery_handles_nanosecond_timestamps(
    tmp_path: Path,
) -> None:
    df = _sample_df(10)
    df["event_timestamp"] = df["event_timestamp"].dt.as_unit("ns") + pd.to_timedelta(
        789, unit="ns"
    )

    prepared = prepare_dataframe_for_bigquery(df)
    assert str(prepared["event_timestamp"].dtype) == "datetime64[us, UTC]"

    parquet_path = tmp_path / "bq_serializable.parquet"
    _pandas_helpers.dataframe_to_parquet(
        prepared, list(TRANSACTIONS_SCHEMA), str(parquet_path)
    )
    assert parquet_path.is_file()
