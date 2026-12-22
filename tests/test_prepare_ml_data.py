"""Check chronological splits, feature export, and the boundaries of the label window."""

from pathlib import Path
from unittest.mock import Mock

import pandas as pd
import pytest

from data import prepare_ml_data as ml


@pytest.mark.parametrize("dataset", ["ops_live", "ops_eval_v1"])
def test_feature_sql_uses_dataset_views_and_only_past_windows(dataset: str) -> None:
    sql = ml.render_features_sql("example-project", dataset)
    for relation in ("ml_features", "metrics_15min", "baseline_metrics"):
        assert f"`example-project.{dataset}.{relation}`" in sql
    assert "RANGE BETWEEN 2700 PRECEDING AND CURRENT ROW" in sql
    assert "RANGE BETWEEN 7 PRECEDING AND 1 PRECEDING" in sql
    assert "coverage.complete_baseline_days = 7" in sql
    assert "r.windows_in_hour = 4" in sql
    assert "SUM(failed_count)" in sql
    assert "SUM(avg_latency_ms * transaction_count)" in sql
    assert ml.LABEL not in sql
    assert all(column in sql for column in ml.MODEL_V2_FEATURES)


def test_unsupported_dataset_is_rejected() -> None:
    with pytest.raises(ValueError, match="Unsupported dataset"):
        ml.render_features_sql("example-project", "other")


def test_training_sql_uses_frozen_source_and_boundary_aligned_labels() -> None:
    sql = ml.render_training_sql("example-project")
    assert "`example-project.ops_live.ml_training_v1`" in sql
    for relation in ("transactions", "metrics_15min", "ml_features"):
        assert f"`example-project.ops_eval_v1.{relation}`" in sql
    assert ml.SPLITS == (
        ("train", "2026-10-08", "2026-10-22"),
        ("validation", "2026-10-22", "2026-10-26"),
        ("test", "2026-10-26", "2026-10-31"),
    )
    for split, start, end in ml.SPLITS:
        assert (
            f"'{split}' AS split, TIMESTAMP '{start}' AS start_at, TIMESTAMP '{end}'"
            in sql
        )
    assert "f.prediction_timestamp < s.end_at" in sql
    assert (
        "TIMESTAMP_ADD(f.prediction_timestamp, INTERVAL 30 MINUTE) <= s.end_at" in sql
    )
    assert "first_window.window_start = f.prediction_timestamp" in sql
    assert (
        "second_window.window_start = TIMESTAMP_ADD(f.prediction_timestamp, INTERVAL 15 MINUTE)"
        in sql
    )
    assert (
        "first_window.transaction_count + second_window.transaction_count >= 30" in sql
    )
    assert len(ml.MODEL_V1_FEATURES) == 6
    assert len(ml.MODEL_V2_FEATURES) == 10
    assert ml.MODEL_V2_FEATURES[:6] == ml.MODEL_V1_FEATURES
    assert ml.LABEL not in ml.MODEL_V2_FEATURES
    assert all(f"f.{column}" in sql for column in ml.MODEL_V2_FEATURES)


def test_dry_run_does_not_create_cloud_client(monkeypatch, capsys) -> None:
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "example-project")
    monkeypatch.setenv("BQ_LOCATION", "EU")
    constructor = Mock()
    monkeypatch.setattr(ml.bigquery, "Client", constructor)
    ml.main(["--prepare", "--export", "--dry-run"])
    constructor.assert_not_called()
    output = capsys.readouterr().out
    assert "ops_live.ml_features" in output
    assert "ops_eval_v1.ml_features" in output
    assert "CREATE OR REPLACE TABLE" in output
    assert "WHERE split = 'test'" in output


def test_export_writes_three_csvs_and_reports_classes(tmp_path: Path, capsys) -> None:
    client = Mock()
    client.query.return_value.result.side_effect = [
        [
            {
                "region": "northern_europe",
                "channel": "card",
                "split": split,
                ml.LABEL: label,
            }
        ]
        for (split, _, _), label in zip(ml.SPLITS, (1, 0, 0), strict=True)
    ]
    ml.report_splits(client, "example-project", "EU", export=True, output_dir=tmp_path)
    for (split, _, end), call in zip(
        ml.SPLITS, client.query.call_args_list, strict=True
    ):
        frame = pd.read_csv(tmp_path / f"{split}.csv")
        assert tuple(frame.columns) == ml.EXPORT_COLUMNS
        assert frame["split"].tolist() == [split]
        assert f"<= TIMESTAMP '{end}'" in call.args[0]
        assert call.kwargs["job_config"].maximum_bytes_billed == ml.MAX_BYTES_BILLED
    assert "train: rows=1, class_0=0, class_1=1" in capsys.readouterr().out
