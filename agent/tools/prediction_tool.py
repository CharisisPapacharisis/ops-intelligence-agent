"""ADK tool for retrieving a point-in-time incident risk score."""

from dotenv import load_dotenv

from agent.operational_config import dataset_and_timestamp
from agent.tools.bigquery_tool import CHANNELS, REGIONS
from ml.predict import (
    CLOUD_ERRORS,
    THRESHOLD,
    PredictionError,
    fetch_features,
    predict_risk,
    required_env,
    utc_timestamp,
)

MODEL_LIMITATION = (
    "This experimental model was trained on synthetic data. Its risk score "
    "is not a calibrated probability and cannot establish P1 or P2 incident severity."
)


def _failure(status: str, code: str, message: str) -> dict:
    """Return a safe error for the caller without SDK or credential details."""
    return {"status": status, "error": {"code": code, "message": message}}


def predict_incident_risk(region: str, channel: str, as_of: str | None = None) -> dict:
    """Get the experimental 30-minute incident risk score for one payment segment.

    Use this tool when the user asks what might happen next for a specific
    region and payment channel. Use operational metrics for observed facts
    and runbook guidance to decide whether an incident should be declared.

    Args:
        region: northern_europe, western_europe, or southern_europe.
        channel: card, bank_transfer, or digital_wallet.
        as_of: Timezone-aware ISO 8601 timestamp. Defaults to the configured
            operational or evaluation time for the configured dataset.

    Returns:
        The score and threshold decision with feature freshness and serving
        metadata, or a structured error if no prediction is available.
    """
    if region not in REGIONS or channel not in CHANNELS:
        return _failure(
            "error",
            "unsupported_segment",
            "Choose one supported region and one payment channel. The value 'all' is not supported.",
        )

    load_dotenv()
    try:
        dataset, timestamp = dataset_and_timestamp(as_of)
        project = required_env("GOOGLE_CLOUD_PROJECT")
        location = required_env("BQ_LOCATION")
        max_bytes = int(required_env("BQ_MAX_BYTES_BILLED"))
        vertex_region = required_env("GCP_REGION")
        endpoint_id = required_env("VERTEX_ENDPOINT_ID")
        model_id = required_env("VERTEX_MODEL_ID")
        model_version = required_env("VERTEX_MODEL_VERSION")
    except ValueError:
        return _failure(
            "error",
            "invalid_configuration",
            "Check the configured dataset, clock, and prediction environment settings.",
        )
    try:
        requested = utc_timestamp(timestamp)
    except ValueError:
        return _failure(
            "error",
            "invalid_timestamp",
            "Use a timezone-aware ISO 8601 as-of timestamp.",
        )

    try:
        observation = fetch_features(
            project=project,
            location=location,
            dataset=dataset,
            region=region,
            channel=channel,
            as_of=requested,
            max_bytes_billed=max_bytes,
        )
    except (PredictionError, *CLOUD_ERRORS):
        return _failure(
            "unavailable",
            "features_unavailable",
            "A valid recent feature window could not be retrieved for this segment.",
        )
    except ValueError:
        return _failure(
            "error", "invalid_configuration", "Check the BigQuery configuration."
        )

    try:
        prediction = predict_risk(
            observation,
            project=project,
            region=vertex_region,
            endpoint_id=endpoint_id,
            model_id=model_id,
            model_version=model_version,
        )
    except (PredictionError, *CLOUD_ERRORS):
        return _failure(
            "unavailable",
            "prediction_unavailable",
            "The Vertex AI endpoint could not return a valid prediction from the configured model.",
        )
    except ValueError:
        return _failure(
            "error", "invalid_configuration", "Check the Vertex AI configuration."
        )

    return {
        "status": "ok",
        "region": prediction["region"],
        "channel": prediction["channel"],
        "as_of": prediction["as_of"],
        "prediction_timestamp": prediction["prediction_timestamp"],
        "horizon_start": prediction["prediction_timestamp"],
        "horizon_end": prediction["horizon_end"],
        "risk_score": prediction["risk_score"],
        "threshold": THRESHOLD,
        "threshold_reached": prediction["risk_score"] >= THRESHOLD,
        "served_model_version_id": prediction["served_model_version_id"],
        "deployed_model_id": prediction["deployed_model_id"],
        "dataset": prediction["dataset"],
        "inference_latency_ms": prediction["inference_latency_ms"],
        "model_limitation": MODEL_LIMITATION,
    }
