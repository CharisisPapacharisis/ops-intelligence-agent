"""Sample Vertex AI traffic with 30 separate requests using one fixed row."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from time import perf_counter

from dotenv import load_dotenv
from google.cloud import aiplatform

from ml.predict import (
    CLOUD_ERRORS,
    MODEL_V2_FEATURES,
    PredictionError,
    finite_number,
    required_env,
    validate_feature,
)

REQUEST_COUNT = 30


def main(argv: Sequence[str] | None = None) -> None:
    """Score the same feature vector repeatedly and summarize observed traffic."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--request", type=Path, default=Path("ml/prediction_request.json")
    )
    args = parser.parse_args(argv)
    load_dotenv()

    try:
        (row,) = json.loads(args.request.read_text(encoding="utf-8"))["instances"]
        vector = [
            validate_feature(value, name)
            for name, value in zip(MODEL_V2_FEATURES, row, strict=True)
        ]
        endpoint = aiplatform.Endpoint(
            required_env("VERTEX_ENDPOINT_ID"),
            project=required_env("GOOGLE_CLOUD_PROJECT"),
            location=required_env("GCP_REGION"),
        )
    except (
        *CLOUD_ERRORS,
        KeyError,
        OSError,
        TypeError,
        ValueError,
        PredictionError,
    ) as exc:
        parser.error(f"Could not prepare prediction requests: {exc}")

    counts: Counter[str] = Counter()
    failed = 0
    for request_id in range(1, REQUEST_COUNT + 1):
        start = perf_counter()
        try:
            response = endpoint.predict(instances=[vector], timeout=30)
            (value,) = response.predictions
            if isinstance(value, list):
                (value,) = value
            score = finite_number(value, "risk score")
            if not 0 <= score <= 1:
                raise PredictionError("Risk score must be between 0 and 1.")
            deployed_id = response.deployed_model_id or "unknown"
            counts[deployed_id] += 1
            result = {
                "deployed_model_id": deployed_id,
                "model_version_id": response.model_version_id or None,
                "risk_score": score,
            }
        except (*CLOUD_ERRORS, TypeError, ValueError, PredictionError) as exc:
            failed += 1
            result = {"error": str(exc)}
        print(
            json.dumps(
                {
                    "request": request_id,
                    **result,
                    "latency_ms": round((perf_counter() - start) * 1000, 1),
                }
            ),
            flush=True,
        )

    successful = sum(counts.values())
    print("\nTraffic observed (% of successful requests)")
    for deployed_id, count in counts.most_common():
        print(f"  {deployed_id}: {count} ({100 * count / successful:.1f}%)")
    print(f"Total: {successful} successful, {failed} failed, {REQUEST_COUNT} attempted")


if __name__ == "__main__":
    main()
