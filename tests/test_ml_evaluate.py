"""Check feature alignment and the separation between threshold selection and held-out scoring."""

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import xgboost as xgb

from ml import evaluate, train


@pytest.fixture
def artifacts(tmp_path: Path) -> tuple[Path, Path, pd.DataFrame]:
    frame = pd.DataFrame({name: np.linspace(0, 1, 16) for name in train.V1_FEATURES})
    frame[train.TARGET] = [0] * 8 + [1] * 8
    names = list(reversed(train.V1_FEATURES))
    matrix = xgb.DMatrix(
        frame[names].to_numpy(),
        label=frame[train.TARGET],
        feature_names=names,
        nthread=1,
    )
    model = xgb.train(
        {"objective": "binary:logistic", "nthread": 1}, matrix, num_boost_round=3
    )
    paths = (tmp_path / "first", tmp_path / "second")
    for path in paths:
        train.save_artifacts(path, model, {"model_version": "v1", "features": names})
    return *paths, frame


def test_validation_comparison_uses_schema_order_and_threshold_grid(
    artifacts, tmp_path: Path, capsys
) -> None:
    first, second, frame = artifacts
    csv = tmp_path / "validation.csv"
    frame.assign(split="validation").to_csv(csv, index=False)
    evaluate.main(
        [
            "--model-a",
            str(first),
            "--model-b",
            str(second),
            "--csv",
            str(csv),
            "--threshold-b",
            "0.35",
            "--output",
            str(tmp_path),
        ]
    )
    results = json.loads((tmp_path / "validation_comparison.json").read_text())[
        "models"
    ]
    assert results["A"]["features"] == list(reversed(train.V1_FEATURES))
    assert [row["threshold"] for row in results["A"]["metrics"]] == list(
        evaluate.VALIDATION_THRESHOLDS
    )
    assert [row["threshold"] for row in results["B"]["metrics"]] == [
        0.1,
        0.2,
        0.3,
        0.35,
        0.4,
        0.5,
    ]
    assert results["B"]["selected_threshold"] == 0.35
    assert results["A"]["feature_importance_gain"][0]["gain"] > 0
    assert results["A"]["metrics"][-1]["confusion_matrix"] == [[8, 0], [0, 8]]
    assert "TN/FP/FN/TP" in capsys.readouterr().out


def test_test_comparison_requires_fixed_independent_thresholds(
    artifacts, tmp_path: Path
) -> None:
    first, second, frame = artifacts
    csv = tmp_path / "synthetic.csv"
    args = [
        "--model-a",
        str(first),
        "--model-b",
        str(second),
        "--csv",
        str(csv),
        "--split",
        "test",
        "--threshold-a",
        "0.2",
        "--output",
        str(tmp_path),
    ]
    with pytest.raises(SystemExit) as exc:
        evaluate.main(args)
    assert exc.value.code == 2  # Requires both thresholds before opening the CSV.
    frame.assign(split="test").to_csv(csv, index=False)
    evaluate.main([*args, "--threshold-b", "0.8"])
    results = json.loads((tmp_path / "test_comparison.json").read_text())["models"]
    assert [row["threshold"] for row in results["A"]["metrics"]] == [0.2]
    assert [row["threshold"] for row in results["B"]["metrics"]] == [0.8]
    assert (
        results["A"]["metrics"][0]["confusion_matrix"]
        != results["B"]["metrics"][0]["confusion_matrix"]
    )


def test_mismatched_model_schema_is_rejected(artifacts) -> None:
    first, _, frame = artifacts
    path = first / "feature_schema.json"
    schema = json.loads(path.read_text())
    schema["features"].reverse()
    path.write_text(json.dumps(schema))
    with pytest.raises(ValueError, match="does not match the saved model"):
        evaluate.evaluate_model(
            first, frame.assign(split="validation"), "validation", [0.5]
        )


@pytest.mark.parametrize(
    ("split_column", "message"),
    [
        (None, "must contain a split column"),
        ("test", "contains rows from another split"),
        ("mixed", "contains rows from another split"),
    ],
)
def test_validation_rejects_unverified_split(artifacts, split_column, message) -> None:
    first, _, frame = artifacts
    if split_column == "mixed":
        frame["split"] = ["validation"] * (len(frame) - 1) + ["test"]
    elif split_column is not None:
        frame["split"] = split_column
    with pytest.raises(ValueError, match=message):
        evaluate.evaluate_model(first, frame, "validation", [0.5])


def test_existing_report_is_protected_before_reading_csv(
    tmp_path: Path, capsys
) -> None:
    report = tmp_path / "test_comparison.json"
    report.write_text("original")
    with pytest.raises(SystemExit) as exc:
        evaluate.main(
            [
                "--model-a",
                str(tmp_path),
                "--csv",
                str(tmp_path / "absent.csv"),
                "--split",
                "test",
                "--threshold-a",
                "0.5",
                "--output",
                str(tmp_path),
            ]
        )
    assert exc.value.code == 2
    assert "Report already exists" in capsys.readouterr().err
    assert report.read_text() == "original"
