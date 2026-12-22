"""Fit an XGBoost incident model from chronological CSV splits.

Train on the training split, monitor validation, and save the fitted model,
ordered feature schema, and metrics. Test evaluation requires explicit opt-in.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from importlib.metadata import version
from io import BytesIO
from pathlib import Path
from shutil import copyfileobj
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd
import xgboost as xgb
from google.cloud import storage
from sklearn.metrics import (
    accuracy_score,
    average_precision_score,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
)

TARGET = "incident_next_30m"
V1_FEATURES = (
    "transaction_count_15m",
    "failure_rate_15m",
    "avg_latency_ms_15m",
    "p95_latency_ms_15m",
    "baseline_failure_rate",
    "baseline_avg_latency_ms",
)
FEATURES = {
    "v1": V1_FEATURES,
    "v2": V1_FEATURES
    + ("failure_rate_60m", "avg_latency_ms_60m", "failure_rate_ratio", "latency_ratio"),
}
RATE_FEATURES = {"failure_rate_15m", "baseline_failure_rate", "failure_rate_60m"}
NUM_BOOST_ROUND = 100
THRESHOLD = 0.5
PARAMETERS = {
    "objective": "binary:logistic",
    "eval_metric": "aucpr",
    "max_depth": 4,
    "eta": 0.1,
    "tree_method": "hist",
    "seed": 42,
    "nthread": 4,
}


def gcs_path(uri: str) -> tuple[str, str]:
    """Return the bucket and object path or prefix from a GCS URI."""
    bucket, _, name = uri.removeprefix("gs://").partition("/")
    if not bucket or not name.strip("/"):
        raise ValueError(f"Expected a GCS bucket and object or prefix: {uri}")
    return bucket, name


def read_csv(path: str, client: storage.Client | None) -> pd.DataFrame:
    """Read a local CSV or download a GCS CSV through the storage client."""
    if path.startswith("gs://"):
        bucket, name = gcs_path(path)
        if client is None:
            raise ValueError("A storage client is required for GCS inputs.")
        return pd.read_csv(
            BytesIO(client.bucket(bucket).blob(name).download_as_bytes())
        )
    return pd.read_csv(path)


def split_arrays(
    frame: pd.DataFrame, model_version: str, split: str
) -> tuple[np.ndarray, np.ndarray]:
    """Validate a split and return model-ordered features and binary labels."""
    features = FEATURES[model_version]
    missing = [column for column in (*features, TARGET) if column not in frame]
    if missing:
        raise ValueError(f"{split}: missing columns: {', '.join(missing)}")
    if frame.empty:
        raise ValueError(f"{split}: CSV contains no observations.")
    if "split" in frame and not frame["split"].eq(split).fillna(False).all():
        raise ValueError(f"{split}: CSV contains rows from another split.")

    labels = pd.to_numeric(frame[TARGET], errors="coerce")
    if not labels.isin([0, 1]).all():
        raise ValueError(f"{split}: labels must be 0 or 1.")
    if split in ("train", "validation") and labels.nunique() != 2:
        raise ValueError(f"{split}: both label classes are required.")

    feature_frame = frame[list(features)]
    numerics = feature_frame.apply(pd.to_numeric, errors="coerce")
    values = numerics.to_numpy(dtype=np.float64)
    invalid = ~np.isfinite(values)
    if "failure_rate_ratio" in features:
        # SQL emits NULL for this ratio when the historical failure rate is zero.
        undefined_ratio = feature_frame["failure_rate_ratio"].isna() & numerics[
            "baseline_failure_rate"
        ].eq(0).fillna(False)
        invalid[:, features.index("failure_rate_ratio")] &= ~undefined_ratio.to_numpy(
            dtype=bool
        )
    if invalid.any() or (values < 0).any() or (values > np.finfo(np.float32).max).any():
        raise ValueError(
            f"{split}: features must be finite, non-negative numerical values representable as float32."
        )
    if any(
        (numerics[column] > 1).any() for column in features if column in RATE_FEATURES
    ):
        raise ValueError(f"{split}: failure rates must be fractions between 0 and 1.")
    return values.astype(np.float32), labels.to_numpy(dtype=np.int32)


def class_weight(labels: np.ndarray) -> float:
    """Return the training negative-to-positive ratio for XGBoost weighting."""
    return float(np.count_nonzero(labels == 0) / np.count_nonzero(labels == 1))


def classification_metrics(
    labels: np.ndarray, probabilities: np.ndarray, threshold: float = THRESHOLD
) -> dict:
    """Compute threshold metrics and average precision from raw scores."""
    predictions = probabilities >= threshold
    prevalence = float(labels.mean())
    return {
        "accuracy": float(accuracy_score(labels, predictions)),
        "precision": float(precision_score(labels, predictions, zero_division=0)),
        "recall": float(recall_score(labels, predictions, zero_division=0)),
        "f1": float(f1_score(labels, predictions, zero_division=0)),
        "average_precision": float(average_precision_score(labels, probabilities))
        if prevalence
        else None,
        "no_skill_average_precision": prevalence,
        "confusion_matrix": confusion_matrix(
            labels, predictions, labels=[0, 1]
        ).tolist(),
        "negative_count": int(np.count_nonzero(labels == 0)),
        "positive_count": int(np.count_nonzero(labels == 1)),
    }


def train_model(
    train: tuple[np.ndarray, np.ndarray],
    validation: tuple[np.ndarray, np.ndarray],
    model_version: str,
) -> tuple[xgb.Booster, dict]:
    """Fit on training rows and return the model and validation report."""
    features = list(FEATURES[model_version])
    train_matrix = xgb.DMatrix(
        train[0], label=train[1], feature_names=features, nthread=4
    )
    validation_matrix = xgb.DMatrix(
        validation[0], label=validation[1], feature_names=features, nthread=4
    )
    params = {**PARAMETERS, "scale_pos_weight": class_weight(train[1])}
    history = {}
    model = xgb.train(
        params,
        train_matrix,
        num_boost_round=NUM_BOOST_ROUND,
        evals=[(validation_matrix, "validation")],
        evals_result=history,
        verbose_eval=False,
    )
    return model, {
        "model_version": model_version,
        "features": features,
        "target": TARGET,
        "threshold": THRESHOLD,
        "parameters": {**params, "num_boost_round": NUM_BOOST_ROUND},
        "library_versions": {
            "xgboost": xgb.__version__,
            **{
                name: version(name)
                for name in ("scikit-learn", "pandas", "numpy", "google-cloud-storage")
            },
        },
        "validation_xgboost_aucpr_by_round": history["validation"]["aucpr"],
        "validation_metrics": classification_metrics(
            validation[1], model.predict(validation_matrix)
        ),
    }


def save_artifacts(output: Path, model: xgb.Booster, metrics: dict) -> tuple[Path, ...]:
    """Write the native model, metrics, and feature schema to unused paths."""
    artifact_dir = output / "model"
    model_path = artifact_dir / "model.bst"
    metrics_path = output / "metrics.json"
    schema_path = output / "feature_schema.json"
    for path in (model_path, metrics_path, schema_path):
        if path.exists() or path.is_symlink():
            raise FileExistsError(
                f"Artifact already exists: {path}. Choose a new output directory."
            )
    schema = {
        "model_version": metrics["model_version"],
        "features": [
            {"name": name, "dtype": "float32"} for name in metrics["features"]
        ],
    }
    metrics_json = json.dumps(metrics, indent=2, allow_nan=False) + "\n"
    schema_json = json.dumps(schema, indent=2) + "\n"
    artifact_dir.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=artifact_dir) as directory:
        staged_model = Path(directory) / "model.bst"
        model.save_model(staged_model)
        with staged_model.open("rb") as source, model_path.open("xb") as destination:
            copyfileobj(source, destination)
    with metrics_path.open("x", encoding="utf-8") as file:
        file.write(metrics_json)
    with schema_path.open("x", encoding="utf-8") as file:
        file.write(schema_json)
    return model_path, metrics_path, schema_path


def main(argv: Sequence[str] | None = None) -> None:
    """Train from the requested CSVs and write artifacts locally or to GCS."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-version", choices=FEATURES, default="v1")
    parser.add_argument("--train-csv", required=True)
    parser.add_argument("--validation-csv", required=True)
    parser.add_argument("--test-csv")
    parser.add_argument("--evaluate-test", action="store_true")
    parser.add_argument(
        "--output", required=True, help="Local output directory or gs://bucket/prefix"
    )
    args = parser.parse_args(argv)
    if args.evaluate_test and not args.test_csv:
        parser.error("--evaluate-test requires --test-csv.")

    sources = {"train": args.train_csv, "validation": args.validation_csv}
    if args.evaluate_test:
        sources["test"] = args.test_csv
    if len(set(sources.values())) != len(sources):
        parser.error("Use separate CSV paths for each split.")
    cloud_output = args.output.startswith("gs://")
    client = (
        storage.Client()
        if cloud_output or any(path.startswith("gs://") for path in sources.values())
        else None
    )
    splits = {
        split: split_arrays(read_csv(path, client), args.model_version, split)
        for split, path in sources.items()
    }

    model, metrics = train_model(
        splits["train"], splits["validation"], args.model_version
    )
    metrics["data_splits"] = {
        split: {
            "source": sources[split],
            "rows": len(labels),
            "positive_count": int(labels.sum()),
            "negative_count": int(len(labels) - labels.sum()),
        }
        for split, (_, labels) in splits.items()
    }
    metrics["test_evaluated"] = args.evaluate_test
    if args.evaluate_test:
        values, labels = splits["test"]
        matrix = xgb.DMatrix(
            values, feature_names=list(FEATURES[args.model_version]), nthread=4
        )
        metrics["test_metrics"] = classification_metrics(labels, model.predict(matrix))

    if cloud_output:
        assert client is not None
        bucket_name, prefix = gcs_path(args.output)
        bucket = client.bucket(bucket_name)
        with TemporaryDirectory() as directory:
            root = Path(directory)
            artifacts = save_artifacts(root, model, metrics)
            uploads = [
                (
                    bucket.blob(
                        f"{prefix.rstrip('/')}/{path.relative_to(root).as_posix()}"
                    ),
                    path,
                )
                for path in artifacts
            ]
            for blob, _ in uploads:
                if blob.exists():
                    raise FileExistsError(
                        f"Cloud artifact already exists: gs://{bucket_name}/{blob.name}"
                    )
            for blob, path in uploads:
                blob.upload_from_filename(str(path), if_generation_match=0)
    else:
        save_artifacts(Path(args.output), model, metrics)

    print("Validation metrics:", json.dumps(metrics["validation_metrics"], indent=2))
    if args.evaluate_test:
        print("Test metrics:", json.dumps(metrics["test_metrics"], indent=2))
    print(f"Artifacts: {args.output}")


if __name__ == "__main__":
    main()
