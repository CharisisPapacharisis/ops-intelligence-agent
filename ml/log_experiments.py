"""Retrospectively record an existing training run in Vertex AI Experiments.

Read the trainer's metrics JSON and log scalar settings and validation
results under a fresh experiment run name.
"""

from __future__ import annotations

import argparse
import json
import math
import os
from collections.abc import Sequence
from pathlib import Path

from dotenv import load_dotenv
from google.cloud import aiplatform

type Scalar = str | int | float
EXPERIMENT = "ops-incident-risk"
SCORE_NAMES = (
    "accuracy",
    "precision",
    "recall",
    "f1",
    "average_precision",
    "no_skill_average_precision",
)


def number(value: object, name: str, *, integer: bool = False) -> int | float:
    """Validate a finite, nonnegative JSON number."""
    valid_types = (int,) if integer else (int, float)
    if type(value) not in valid_types or not math.isfinite(value) or value < 0:
        raise ValueError(
            f"{name} must be a nonnegative {'integer' if integer else 'number'}."
        )
    return value


def score(value: object, name: str) -> int | float:
    """Validate a scalar metric or threshold in the interval [0, 1]."""
    result = number(value, name)
    if result > 1:
        raise ValueError(f"{name} must be between 0 and 1.")
    return result


def experiment_values(
    metadata: dict,
    model_uri: str,
    dataset_version: str,
    job_id: str | None = None,
) -> tuple[dict[str, Scalar], dict[str, int | float]]:
    """Extract scalar experiment values from the trainer's metrics document."""
    bucket, _, path = model_uri.removeprefix("gs://").partition("/")
    if (
        not model_uri.startswith("gs://")
        or not bucket
        or not path.strip("/")
        or any(character.isspace() for character in model_uri)
    ):
        raise ValueError("Model artifact URI must be a gs://bucket/path URI.")
    if not dataset_version.strip() or (job_id is not None and not job_id.strip()):
        raise ValueError(
            "Dataset version and any supplied training job ID must be nonempty."
        )
    try:
        model_version = metadata["model_version"]
        features = metadata["features"]
        training = metadata["parameters"]
        validation = metadata["validation_metrics"]
        if model_version not in ("v1", "v2"):
            raise ValueError("Unsupported model version.")
        if (
            not isinstance(features, list)
            or len(features) != (6 if model_version == "v1" else 10)
            or any(not isinstance(name, str) or not name.strip() for name in features)
            or len(set(features)) != len(features)
        ):
            raise ValueError("Invalid ordered feature list for the model version.")
        params: dict[str, Scalar] = {
            "model_version": model_version,
            "algorithm": "xgboost",
            "num_features": len(features),
            "feature_names": ", ".join(features),
            "max_depth": number(training["max_depth"], "max_depth", integer=True),
            "learning_rate": score(training["eta"], "eta"),
            "num_boost_round": number(
                training["num_boost_round"], "num_boost_round", integer=True
            ),
            "scale_pos_weight": number(
                training["scale_pos_weight"], "scale_pos_weight"
            ),
            "seed": number(training["seed"], "seed", integer=True),
            "classification_threshold": score(metadata["threshold"], "threshold"),
            "dataset_version": dataset_version,
            "model_artifact_uri": model_uri,
            "tracking_mode": "retrospective",
        }
        if job_id is not None:
            params["training_job_id"] = job_id
        if params["num_boost_round"] == 0 or params["scale_pos_weight"] == 0:
            raise ValueError("Boosting rounds and class weight must be positive.")
        (tn, fp), (fn, tp) = validation["confusion_matrix"]
        metrics = {name: score(validation[name], name) for name in SCORE_NAMES}
        metrics.update(
            {
                name: number(value, name, integer=True)
                for name, value in {
                    "true_negatives": tn,
                    "false_positives": fp,
                    "false_negatives": fn,
                    "true_positives": tp,
                    "positive_count": validation["positive_count"],
                    "negative_count": validation["negative_count"],
                }.items()
            }
        )
    except (KeyError, TypeError) as exc:
        raise ValueError(f"Invalid metrics metadata: {exc}") from exc
    if metrics["positive_count"] != tp + fn or metrics["negative_count"] != tn + fp:
        raise ValueError("Confusion matrix does not match validation class counts.")
    return params, metrics


def main(argv: Sequence[str] | None = None) -> None:
    """Validate the saved report and log it to a new run without TensorBoard."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--metrics", type=Path, required=True)
    parser.add_argument("--run-name", required=True)
    parser.add_argument("--model-uri", required=True)
    parser.add_argument("--dataset-version", required=True)
    parser.add_argument("--job-id", help="Optional original Vertex AI custom job ID")
    args = parser.parse_args(argv)
    load_dotenv()
    project = os.getenv("GOOGLE_CLOUD_PROJECT", "").strip()
    region = os.getenv("GCP_REGION", "").strip()
    if not project or not region:
        parser.error("Set GOOGLE_CLOUD_PROJECT and GCP_REGION.")
    if not args.run_name.strip():
        parser.error("--run-name must be nonempty.")
    try:
        metadata = json.loads(args.metrics.read_text(encoding="utf-8"))
        params, metrics = experiment_values(
            metadata, args.model_uri, args.dataset_version, args.job_id
        )
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

    aiplatform.init(
        project=project,
        location=region,
        experiment=EXPERIMENT,
        experiment_tensorboard=False,
    )
    with aiplatform.start_run(run=args.run_name, resume=False):
        aiplatform.log_params(params)
        aiplatform.log_metrics(metrics)
    print(f"Recorded retrospective results in {EXPERIMENT}/{args.run_name}.")


if __name__ == "__main__":
    main()
