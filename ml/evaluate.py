"""Compare saved incident models on a local validation or test CSV.

Validation supports a threshold sweep. Held-out evaluation requires one fixed
threshold per model. The same models are scored without retraining.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from pathlib import Path

import pandas as pd
import xgboost as xgb

from ml.train import FEATURES, classification_metrics, split_arrays

VALIDATION_THRESHOLDS = (0.1, 0.2, 0.3, 0.4, 0.5)


def evaluate_model(
    artifact_dir: Path,
    frame: pd.DataFrame,
    split: str,
    thresholds: Sequence[float],
) -> dict:
    """Score a split in schema order and report cutoff metrics and gain."""
    if "split" not in frame:
        raise ValueError(f"{split}: evaluation CSV must contain a split column.")
    schema = json.loads(
        (artifact_dir / "feature_schema.json").read_text(encoding="utf-8")
    )
    model_version = schema["model_version"]
    features = [feature["name"] for feature in schema["features"]]
    expected = FEATURES.get(model_version)
    if expected is None or sorted(features) != sorted(expected):
        raise ValueError(
            f"{artifact_dir}: feature schema does not match model version {model_version!r}."
        )

    values, labels = split_arrays(frame, model_version, split)
    model = xgb.Booster(params={"nthread": 4})
    model.load_model(artifact_dir / "model" / "model.bst")
    if model.num_features() != len(features) or (
        model.feature_names is not None and model.feature_names != features
    ):
        raise ValueError(
            f"{artifact_dir}: feature schema does not match the saved model."
        )
    ordered_values = values[:, [expected.index(name) for name in features]]
    matrix = xgb.DMatrix(ordered_values, feature_names=features, nthread=4)
    probabilities = model.predict(matrix)
    gain = model.get_score(importance_type="gain")
    importance = sorted(
        [
            {"feature": name, "gain": float(gain.get(name, gain.get(f"f{index}", 0.0)))}
            for index, name in enumerate(features)
        ],
        key=lambda item: item["gain"],
        reverse=True,
    )
    return {
        "artifact_dir": str(artifact_dir),
        "model_version": model_version,
        "features": features,
        "feature_importance_gain": importance,
        "metrics": [
            {
                "threshold": threshold,
                **classification_metrics(labels, probabilities, threshold),
            }
            for threshold in thresholds
        ],
    }


def print_comparison(models: dict[str, dict]) -> None:
    """Show threshold metrics followed by each model's gain ranking."""
    print("Model   Cutoff Accuracy Precision  Recall      F1      AP  TN/FP/FN/TP")
    for slot, result in models.items():
        label = f"{slot}/{result['model_version']}"
        for row in result["metrics"]:
            (tn, fp), (fn, tp) = row["confusion_matrix"]
            ap = (
                "n/a"
                if row["average_precision"] is None
                else f"{row['average_precision']:.3f}"
            )
            print(
                f"{label:<7} {row['threshold']:>6.3g} {row['accuracy']:>8.3f} "
                f"{row['precision']:>9.3f} {row['recall']:>7.3f} {row['f1']:>7.3f} "
                f"{ap:>7}  {tn}/{fp}/{fn}/{tp}"
            )
    for slot, result in models.items():
        gains = ", ".join(
            f"{item['feature']}={item['gain']:.3g}"
            for item in result["feature_importance_gain"]
        )
        print(f"{slot} ({result['artifact_dir']}) gain: {gains}")


def main(argv: Sequence[str] | None = None) -> None:
    """Run the requested comparison and write a new JSON report."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--model-a", type=Path, required=True, help="First training artifact directory"
    )
    parser.add_argument(
        "--model-b", type=Path, help="Second training artifact directory"
    )
    parser.add_argument(
        "--csv", type=Path, required=True, help="Local validation or test CSV"
    )
    parser.add_argument("--split", choices=("validation", "test"), default="validation")
    parser.add_argument("--threshold-a", type=float)
    parser.add_argument("--threshold-b", type=float)
    parser.add_argument("--output", type=Path, default=Path("ml/artifacts/evaluation"))
    args = parser.parse_args(argv)
    if args.model_b is None and args.threshold_b is not None:
        parser.error("--threshold-b requires --model-b.")

    models = {"A": (args.model_a, args.threshold_a)}
    if args.model_b is not None:
        models["B"] = (args.model_b, args.threshold_b)
    thresholds_by_model = {}
    for slot, (_, threshold) in models.items():
        if threshold is not None and not 0 <= threshold <= 1:
            parser.error(f"--threshold-{slot.lower()} must be between 0 and 1.")
        if args.split == "test":
            if threshold is None:
                parser.error(f"Test evaluation requires --threshold-{slot.lower()}.")
            thresholds_by_model[slot] = [threshold]
        else:
            thresholds = set(VALIDATION_THRESHOLDS)
            if threshold is not None:
                thresholds.add(threshold)
            thresholds_by_model[slot] = sorted(thresholds)

    path = args.output / f"{args.split}_comparison.json"
    if path.exists() or path.is_symlink():
        parser.error(f"Report already exists: {path}. Choose a new --output directory.")
    frame = pd.read_csv(args.csv)
    results = {
        slot: {
            **evaluate_model(directory, frame, args.split, thresholds_by_model[slot]),
            "selected_threshold": threshold,
        }
        for slot, (directory, threshold) in models.items()
    }
    print_comparison(results)
    args.output.mkdir(parents=True, exist_ok=True)
    report = {
        "split": args.split,
        "csv": str(args.csv),
        "rows": len(frame),
        "models": results,
    }
    payload = json.dumps(report, indent=2, allow_nan=False) + "\n"
    with path.open("x", encoding="utf-8") as file:
        file.write(payload)
    print(f"JSON: {path}")


if __name__ == "__main__":
    main()
