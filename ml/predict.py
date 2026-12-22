"""Look up payment features in BigQuery and score them on Vertex AI.

Use fetch_features and predict_risk from application code, or run the CLI
for one segment. Features-only mode stops after the BigQuery lookup.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from numbers import Real
from time import perf_counter

from dotenv import load_dotenv
from google.api_core.exceptions import GoogleAPIError
from google.auth.exceptions import GoogleAuthError
from google.cloud import aiplatform, bigquery

from data.deploy_views import ALLOWED_DATASETS, validate_dataset
from data.prepare_ml_data import MODEL_V2_FEATURES

THRESHOLD = 0.5
FAILURE_RATE_FEATURES = {
    "failure_rate_15m",
    "baseline_failure_rate",
    "failure_rate_60m",
}
MAX_FEATURE_AGE = timedelta(minutes=15)
PREDICTION_HORIZON = timedelta(minutes=30)
CLOUD_ERRORS = (GoogleAPIError, GoogleAuthError, TimeoutError)


class PredictionError(RuntimeError):
    """A feature lookup or prediction could not produce a valid result."""


def utc_timestamp(value: str | datetime) -> datetime:
    """Normalize an explicitly timezone-aware timestamp to UTC."""
    try:
        timestamp = datetime.fromisoformat(value) if isinstance(value, str) else value
        if not isinstance(timestamp, datetime) or timestamp.utcoffset() is None:
            raise ValueError
        return timestamp.astimezone(UTC)
    except (ValueError, OverflowError) as exc:
        raise ValueError("Expected a timezone-aware ISO 8601 timestamp.") from exc


def finite_number(value: object, name: str) -> float:
    """Convert a numeric value to a finite float or name the invalid field."""
    if isinstance(value, (Real, Decimal)) and not isinstance(value, bool):
        try:
            result = float(value)
            if math.isfinite(result):
                return result
        except (ValueError, OverflowError):
            pass
    raise PredictionError(f"{name} must be a finite numeric value.")


def validate_feature(value: object, name: str) -> float:
    """Validate feature ranges while allowing ratios above one."""
    number = finite_number(value, name)
    if name in FAILURE_RATE_FEATURES and not 0 <= number <= 1:
        raise PredictionError(f"{name} must be a fraction between 0 and 1.")
    if number < 0:
        raise PredictionError(f"{name} must be nonnegative.")
    return number


def fetch_features(
    *,
    project: str,
    location: str,
    dataset: str,
    region: str,
    channel: str,
    as_of: datetime,
    max_bytes_billed: int,
    client: bigquery.Client | None = None,
) -> dict:
    """Read the latest feature row ending at or before as_of for this segment.

    Reject absent, invalid, or more-than-15-minute-old rows. Return the actual
    observation time and the 30-minute forecast end in a JSON-ready result.
    """
    validate_dataset(dataset)
    if not re.fullmatch(r"[a-z][a-z0-9-]*", project):
        raise ValueError("Invalid GOOGLE_CLOUD_PROJECT.")
    if not region.strip() or not channel.strip():
        raise ValueError("Region and payment channel must be nonempty.")
    if max_bytes_billed <= 0:
        raise ValueError("BQ_MAX_BYTES_BILLED must be positive.")
    as_of = utc_timestamp(as_of)

    columns = ", ".join(MODEL_V2_FEATURES)
    sql = f"""
        SELECT prediction_timestamp, {columns}
        FROM `{project}.{dataset}.ml_features`
        WHERE region = @region
          AND channel = @channel
          AND prediction_timestamp <= @as_of
        ORDER BY prediction_timestamp DESC
        LIMIT 1
    """
    config = bigquery.QueryJobConfig(
        maximum_bytes_billed=max_bytes_billed,
        query_parameters=[
            bigquery.ScalarQueryParameter("region", "STRING", region),
            bigquery.ScalarQueryParameter("channel", "STRING", channel),
            bigquery.ScalarQueryParameter("as_of", "TIMESTAMP", as_of),
        ],
    )
    try:
        if client is None:
            client = bigquery.Client(project=project, location=location)
        rows = client.query(sql, location=location, job_config=config).result(
            timeout=60
        )
        row = next(iter(rows), None)
    except CLOUD_ERRORS as exc:
        raise PredictionError(f"BigQuery feature lookup failed: {exc}") from exc
    if row is None:
        raise PredictionError(
            f"No feature window for {region}/{channel} in {dataset} at or before {as_of.isoformat()}."
        )
    try:
        observed_at = utc_timestamp(row["prediction_timestamp"])
    except (KeyError, ValueError) as exc:
        raise PredictionError(
            "BigQuery returned an invalid prediction_timestamp."
        ) from exc
    if observed_at > as_of:
        raise PredictionError(
            "BigQuery returned a feature observation after the requested as-of timestamp."
        )
    if as_of - observed_at > MAX_FEATURE_AGE:
        raise PredictionError(
            f"Feature observation {observed_at.isoformat()} is stale by more than 15 minutes."
        )

    features = {}
    for name in MODEL_V2_FEATURES:
        try:
            value = row[name]
        except KeyError as exc:
            raise PredictionError(f"BigQuery feature row is missing {name}.") from exc
        features[name] = validate_feature(value, name)
    return {
        "region": region,
        "channel": channel,
        "prediction_timestamp": observed_at.isoformat(),
        "as_of": as_of.isoformat(),
        "horizon_end": (observed_at + PREDICTION_HORIZON).isoformat(),
        "dataset": dataset,
        "features": features,
    }


def validate_prediction_target(
    endpoint_id: str, model_id: str, model_version: str
) -> None:
    """Validate the configured Vertex target against the v2 feature schema."""
    if model_version != "v2":
        raise ValueError("VERTEX_MODEL_VERSION must be v2 for this feature schema.")
    if not endpoint_id.isdecimal() or not model_id.isdecimal():
        raise ValueError("VERTEX_ENDPOINT_ID and VERTEX_MODEL_ID must be numeric IDs.")


def predict_risk(
    observation: dict,
    *,
    project: str,
    region: str,
    endpoint_id: str,
    model_id: str,
    model_version: str,
) -> dict:
    """Send one ordered v2 feature vector and classify its risk score.

    The endpoint routes the request. When it reports a served version ID,
    resolve the configured v2 alias and verify that the IDs match.
    """
    validate_prediction_target(endpoint_id, model_id, model_version)
    scope = f"projects/{project}/locations/{region}"
    endpoint_name = f"{scope}/endpoints/{endpoint_id}"
    try:
        vector = [
            validate_feature(observation["features"][name], name)
            for name in MODEL_V2_FEATURES
        ]
    except KeyError as exc:
        raise PredictionError(f"Missing prediction feature: {exc}.") from exc
    try:
        endpoint = aiplatform.Endpoint(endpoint_name, project=project, location=region)
        started = perf_counter()
        response = endpoint.predict(instances=[vector], timeout=30)
        latency_ms = (perf_counter() - started) * 1000
    except CLOUD_ERRORS as exc:
        raise PredictionError(f"Vertex AI endpoint prediction failed: {exc}") from exc

    predictions = response.predictions
    if not isinstance(predictions, list) or len(predictions) != 1:
        raise PredictionError("Vertex AI did not return exactly one prediction.")
    value = predictions[0]
    if isinstance(value, list) and len(value) == 1:
        value = value[0]
    risk_score = finite_number(value, "Vertex AI risk score")
    if not 0 <= risk_score <= 1:
        raise PredictionError("Vertex AI risk score must be between 0 and 1.")

    served_model = response.model_resource_name or None
    served_version = response.model_version_id or None
    if served_model and served_model.rsplit("/", 1)[-1].split("@")[0] != model_id:
        raise PredictionError(
            f"Unexpected served model: {served_model}. Expected model ID {model_id}."
        )
    if served_version:
        try:
            expected_version = aiplatform.Model(
                f"{scope}/models/{model_id}",
                project=project,
                location=region,
                version=model_version,
            ).version_id
        except CLOUD_ERRORS as exc:
            raise PredictionError(
                f"Could not resolve Vertex AI model version {model_version}: {exc}"
            ) from exc
        if served_version != expected_version:
            raise PredictionError(
                f"Unexpected served model version: {served_version}. Expected {model_version} (ID {expected_version})."
            )

    return {
        **observation,
        "risk_score": risk_score,
        "classification": "high_risk" if risk_score >= THRESHOLD else "low_risk",
        "threshold": THRESHOLD,
        "endpoint_id": endpoint_id,
        "requested_model_id": model_id,
        "requested_model_version": model_version,
        "served_model_resource": served_model,
        "served_model_version_id": served_version,
        "deployed_model_id": response.deployed_model_id or None,
        "inference_latency_ms": latency_ms,
    }


def required_env(name: str) -> str:
    """Read a required setting and identify it if missing or blank."""
    value = os.getenv(name, "").strip()
    if not value:
        raise ValueError(f"Set {name} in the environment.")
    return value


def main(argv: Sequence[str] | None = None) -> None:
    """Read the CLI settings and emit one JSON observation or prediction."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--region", required=True, help="Payment region")
    parser.add_argument("--channel", required=True)
    parser.add_argument("--dataset", choices=ALLOWED_DATASETS)
    parser.add_argument("--as-of", help="Timezone-aware ISO 8601 timestamp")
    parser.add_argument("--features-only", action="store_true")
    args = parser.parse_args(argv)
    load_dotenv()
    try:
        project = required_env("GOOGLE_CLOUD_PROJECT")
        dataset = validate_dataset(
            args.dataset if args.dataset is not None else required_env("BQ_DATASET")
        )
        timestamp_env = "EVAL_AS_OF" if dataset == "ops_eval_v1" else "OPS_AS_OF"
        observation = fetch_features(
            project=project,
            location=required_env("BQ_LOCATION"),
            dataset=dataset,
            region=args.region,
            channel=args.channel,
            as_of=utc_timestamp(
                args.as_of if args.as_of is not None else required_env(timestamp_env)
            ),
            max_bytes_billed=int(required_env("BQ_MAX_BYTES_BILLED")),
        )
        result = (
            observation
            if args.features_only
            else predict_risk(
                observation,
                project=project,
                region=required_env("GCP_REGION"),
                endpoint_id=required_env("VERTEX_ENDPOINT_ID"),
                model_id=required_env("VERTEX_MODEL_ID"),
                model_version=required_env("VERTEX_MODEL_VERSION"),
            )
        )
    except (ValueError, PredictionError) as exc:
        parser.exit(2, json.dumps({"error": str(exc)}) + "\n")
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
