"""Check which saved training parameters and validation metrics reach Vertex AI Experiments."""

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from ml import log_experiments as logger
from ml.train import V1_FEATURES


@pytest.fixture
def metadata() -> dict:
    return {
        "model_version": "v1",
        "features": list(V1_FEATURES),
        "threshold": 0.5,
        "parameters": {
            "max_depth": 4,
            "eta": 0.1,
            "num_boost_round": 100,
            "scale_pos_weight": 30.4,
            "seed": 42,
        },
        "validation_metrics": {
            "accuracy": 0.8,
            "precision": 0.5,
            "recall": 0.5,
            "f1": 0.5,
            "average_precision": 0.4,
            "no_skill_average_precision": 0.2,
            "confusion_matrix": [[7, 1], [1, 1]],
            "positive_count": 2,
            "negative_count": 8,
        },
    }


def test_extracts_ordered_parameters_and_scalar_validation_metrics(metadata) -> None:
    uri = "gs://artifacts/models/v1/run-001/model/"
    params, metrics = logger.experiment_values(metadata, uri, "dataset-v1", "123")
    assert params == {
        "model_version": "v1",
        "algorithm": "xgboost",
        "num_features": 6,
        "feature_names": ", ".join(V1_FEATURES),
        "max_depth": 4,
        "learning_rate": 0.1,
        "num_boost_round": 100,
        "scale_pos_weight": 30.4,
        "seed": 42,
        "classification_threshold": 0.5,
        "dataset_version": "dataset-v1",
        "model_artifact_uri": uri,
        "tracking_mode": "retrospective",
        "training_job_id": "123",
    }
    assert metrics == {
        "accuracy": 0.8,
        "precision": 0.5,
        "recall": 0.5,
        "f1": 0.5,
        "average_precision": 0.4,
        "no_skill_average_precision": 0.2,
        "true_negatives": 7,
        "false_positives": 1,
        "false_negatives": 1,
        "true_positives": 1,
        "positive_count": 2,
        "negative_count": 8,
    }


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("positive_count", 3, "does not match"),
        ("average_precision", float("nan"), "average_precision"),
        ("confusion_matrix", [[7, 1], [1, -1]], "true_positives"),
    ],
)
def test_rejects_bad_validation_metadata(metadata, field, value, message) -> None:
    metadata["validation_metrics"][field] = value
    with pytest.raises(ValueError, match=message):
        logger.experiment_values(metadata, "gs://artifacts/model/", "dataset-v1")


def test_cli_creates_run_without_tensorboard_or_resume(
    metadata, tmp_path: Path, monkeypatch
) -> None:
    path = tmp_path / "metrics.json"
    path.write_text(json.dumps(metadata), encoding="utf-8")
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "project-id")
    monkeypatch.setenv("GCP_REGION", "europe-west1")
    sdk = MagicMock()
    monkeypatch.setattr(logger, "aiplatform", sdk)
    args = [
        "--metrics",
        str(path),
        "--run-name",
        "v1-retro",
        "--model-uri",
        "gs://artifacts/model/",
        "--dataset-version",
        "dataset-v1",
    ]
    logger.main(args)
    sdk.init.assert_called_once_with(
        project="project-id",
        location="europe-west1",
        experiment="ops-incident-risk",
        experiment_tensorboard=False,
    )
    sdk.start_run.assert_called_once_with(run="v1-retro", resume=False)
    sdk.log_params.assert_called_once()
    sdk.log_metrics.assert_called_once()
    sdk.reset_mock()
    sdk.start_run.side_effect = RuntimeError("Experiment Run already exists.")
    with pytest.raises(RuntimeError, match="already exists"):
        logger.main(args)
    sdk.log_params.assert_not_called()
    sdk.log_metrics.assert_not_called()
