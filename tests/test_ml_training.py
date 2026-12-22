"""Check split handling, training results, and protections against overwriting artifacts."""

import json
from pathlib import Path
from unittest.mock import Mock

import numpy as np
import pandas as pd
import pytest
import xgboost as xgb

from data.prepare_ml_data import MODEL_V1_FEATURES, MODEL_V2_FEATURES
from ml import train


@pytest.mark.parametrize(
    "filename", ["model/model.bst", "metrics.json", "feature_schema.json"]
)
def test_existing_artifact_prevents_saving_any_outputs(
    tmp_path: Path, filename: str
) -> None:
    existing = tmp_path / filename
    existing.parent.mkdir(parents=True, exist_ok=True)
    existing.write_bytes(b"original")
    model = Mock()
    with pytest.raises(FileExistsError, match="Choose a new output directory"):
        train.save_artifacts(tmp_path, model, {"model_version": "v1", "features": []})
    model.save_model.assert_not_called()
    assert existing.read_bytes() == b"original"
    assert [path for path in tmp_path.rglob("*") if path.is_file()] == [existing]


@pytest.fixture
def frame() -> pd.DataFrame:
    data = {
        feature: np.linspace(0.01, 0.9, 20) for feature in reversed(MODEL_V2_FEATURES)
    }
    data[train.TARGET] = [0] * 15 + [1] * 5
    data["region"] = ["northern_europe"] * 20
    return pd.DataFrame(data)


@pytest.mark.parametrize(
    ("model_version", "features"),
    [("v1", MODEL_V1_FEATURES), ("v2", MODEL_V2_FEATURES)],
)
def test_feature_order(frame, model_version, features) -> None:
    frame[features[0]] = 10
    values, labels = train.split_arrays(frame, model_version, "train")
    assert train.FEATURES[model_version] == features
    np.testing.assert_array_equal(
        values, frame[list(features)].to_numpy(dtype=np.float32)
    )
    np.testing.assert_array_equal(labels, frame[train.TARGET])


def test_missing_feature_rejected(frame) -> None:
    with pytest.raises(ValueError, match="missing columns: latency_ratio"):
        train.split_arrays(frame.drop(columns="latency_ratio"), "v2", "train")


def test_v2_accepts_undefined_ratio_for_zero_failure_baseline(frame) -> None:
    frame.loc[0, "baseline_failure_rate"] = 0
    frame.loc[0, "failure_rate_ratio"] = np.nan
    values, _ = train.split_arrays(frame, "v2", "train")
    assert np.isnan(values[0, MODEL_V2_FEATURES.index("failure_rate_ratio")])


@pytest.mark.parametrize(
    ("baseline", "ratio"), [(0.01, np.nan), (0, "invalid"), (0, np.inf)]
)
def test_v2_rejects_other_invalid_ratios(frame, baseline, ratio) -> None:
    frame["failure_rate_ratio"] = frame["failure_rate_ratio"].astype(object)
    frame.loc[0, "baseline_failure_rate"] = baseline
    frame.loc[0, "failure_rate_ratio"] = ratio
    with pytest.raises(ValueError, match="features must be finite"):
        train.split_arrays(frame, "v2", "train")


@pytest.mark.parametrize("value", [2, -1, 0.5, None, "incident"])
def test_invalid_labels_rejected(frame, value) -> None:
    frame[train.TARGET] = frame[train.TARGET].astype(object)
    frame.loc[0, train.TARGET] = value
    with pytest.raises(ValueError, match="labels must be 0 or 1"):
        train.split_arrays(frame, "v1", "train")


def test_validation_requires_both_classes(frame) -> None:
    frame[train.TARGET] = 0
    with pytest.raises(ValueError, match="both label classes"):
        train.split_arrays(frame, "v1", "validation")


def test_class_weight_and_metrics() -> None:
    assert train.class_weight(np.array([0, 0, 0, 1])) == 3
    metrics = train.classification_metrics(
        np.array([0, 0, 1, 1]), np.array([0.1, 0.6, 0.5, 0.9])
    )
    assert metrics["confusion_matrix"] == [[1, 1], [0, 2]]
    assert metrics["accuracy"] == 0.75
    assert metrics["precision"] == pytest.approx(2 / 3)
    assert metrics["recall"] == 1
    assert metrics["f1"] == 0.8
    assert metrics["average_precision"] == pytest.approx(5 / 6)
    assert metrics["no_skill_average_precision"] == 0.5


def test_cli_trains_v1_and_does_not_read_test_by_default(frame, tmp_path: Path) -> None:
    train_csv = tmp_path / "train.csv"
    validation_csv = tmp_path / "validation.csv"
    frame.to_csv(train_csv, index=False)
    frame.iloc[10:].to_csv(validation_csv, index=False)
    output = tmp_path / "output"
    train.main(
        [
            "--model-version",
            "v1",
            "--train-csv",
            str(train_csv),
            "--validation-csv",
            str(validation_csv),
            "--test-csv",
            str(tmp_path / "absent.csv"),
            "--output",
            str(output),
        ]
    )
    metrics = json.loads((output / "metrics.json").read_text())
    assert not metrics["test_evaluated"]
    assert metrics["library_versions"]["xgboost"] == xgb.__version__
    assert metrics["parameters"]["scale_pos_weight"] == 3
    assert metrics["validation_metrics"]["positive_count"] == 5
    model = xgb.Booster()
    model.load_model(output / "model" / "model.bst")
    assert model.num_boosted_rounds() == 100
    assert model.feature_names == list(MODEL_V1_FEATURES)
    schema = json.loads((output / "feature_schema.json").read_text())
    assert [feature["name"] for feature in schema["features"]] == list(
        MODEL_V1_FEATURES
    )
