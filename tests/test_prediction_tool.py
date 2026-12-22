"""Check how the agent tool scopes and reports a prediction from the endpoint client."""

import json
from datetime import UTC, datetime
from unittest.mock import Mock

import pytest
from google.api_core.exceptions import NotFound, ServiceUnavailable

from agent.tools import prediction_tool


@pytest.fixture
def prediction_client(monkeypatch):
    settings = {
        "GOOGLE_CLOUD_PROJECT": "example-project",
        "BQ_LOCATION": "EU",
        "BQ_DATASET": "ops_live",
        "OPS_EVAL_MODE": "0",
        "BQ_MAX_BYTES_BILLED": "100000",
        "OPS_AS_OF": "2026-10-31T02:00:00Z",
        "EVAL_AS_OF": "2026-10-30T00:00:00Z",
        "GCP_REGION": "europe-west1",
        "VERTEX_ENDPOINT_ID": "100001",
        "VERTEX_MODEL_ID": "123",
        "VERTEX_MODEL_VERSION": "v2",
    }
    for key, value in settings.items():
        monkeypatch.setenv(key, value)
    fetch = Mock()
    score = Mock()
    monkeypatch.setattr(prediction_tool, "fetch_features", fetch)
    monkeypatch.setattr(prediction_tool, "predict_risk", score)
    fetch.return_value = {"features": {"transaction_count_15m": 10}}
    score.return_value = {
        "region": "northern_europe",
        "channel": "card",
        "as_of": "2026-10-31T02:00:00+00:00",
        "prediction_timestamp": "2026-10-31T01:45:00+00:00",
        "horizon_end": "2026-10-31T02:15:00+00:00",
        "risk_score": 0.5,
        "served_model_version_id": "3",
        "deployed_model_id": "200",
        "dataset": "ops_live",
        "inference_latency_ms": 31.7,
    }
    return fetch, score


def test_success_preserves_observed_time_and_serving_metadata(prediction_client):
    fetch, score = prediction_client
    result = prediction_tool.predict_incident_risk("northern_europe", "card")
    fetch.assert_called_once_with(
        project="example-project",
        location="EU",
        dataset="ops_live",
        region="northern_europe",
        channel="card",
        as_of=datetime(2026, 10, 31, 2, tzinfo=UTC),
        max_bytes_billed=100_000,
    )
    score.assert_called_once_with(
        fetch.return_value,
        project="example-project",
        region="europe-west1",
        endpoint_id="100001",
        model_id="123",
        model_version="v2",
    )
    assert result == {
        **score.return_value,
        "status": "ok",
        "horizon_start": "2026-10-31T01:45:00+00:00",
        "threshold": 0.5,
        "threshold_reached": True,
        "model_limitation": prediction_tool.MODEL_LIMITATION,
    }
    assert "synthetic" in result["model_limitation"]
    assert "not a calibrated probability" in result["model_limitation"]
    json.dumps(result, allow_nan=False)


def test_evaluation_clock_and_explicit_timestamp(prediction_client, monkeypatch):
    fetch, score = prediction_client
    monkeypatch.setenv("OPS_EVAL_MODE", "1")
    score.return_value.update(
        dataset="ops_eval_v1",
        risk_score=0.49,
        served_model_version_id=None,
        deployed_model_id=None,
    )
    result = prediction_tool.predict_incident_risk("northern_europe", "card")
    assert fetch.call_args.kwargs["dataset"] == "ops_eval_v1"
    assert fetch.call_args.kwargs["as_of"] == datetime(2026, 10, 30, tzinfo=UTC)
    assert result["threshold_reached"] is False
    assert result["served_model_version_id"] is None
    assert result["deployed_model_id"] is None
    assert score.call_args.kwargs["model_version"] == "v2"
    assert score.call_args.kwargs["endpoint_id"] == "100001"
    prediction_tool.predict_incident_risk(
        "northern_europe", "card", "2026-10-31T01:00:00+01:00"
    )
    assert fetch.call_args.kwargs["as_of"] == datetime(2026, 10, 31, tzinfo=UTC)


@pytest.mark.parametrize(
    ("region", "channel"),
    [
        ("all", "card"),
        ("northern_europe", "all"),
        ("unknown", "card"),
        ("western_europe", "unknown"),
    ],
)
def test_rejects_unsupported_or_aggregated_segments(prediction_client, region, channel):
    fetch, score = prediction_client
    result = prediction_tool.predict_incident_risk(region, channel)
    assert result["status"] == "error"
    assert result["error"]["code"] == "unsupported_segment"
    fetch.assert_not_called()
    score.assert_not_called()


@pytest.mark.parametrize(
    "failure",
    [
        prediction_tool.PredictionError("bad score with private diagnostic detail"),
        ServiceUnavailable("private diagnostic detail"),
        NotFound("private diagnostic detail"),
    ],
)
def test_endpoint_failures_return_no_score(prediction_client, failure):
    _, score = prediction_client
    score.side_effect = failure
    result = prediction_tool.predict_incident_risk("northern_europe", "card")
    assert result["status"] == "unavailable"
    assert result["error"]["code"] == "prediction_unavailable"
    assert "risk_score" not in result
    assert "private diagnostic detail" not in json.dumps(result)


def test_stale_features_never_reach_endpoint(prediction_client):
    fetch, score = prediction_client
    fetch.side_effect = prediction_tool.PredictionError("stale features")
    result = prediction_tool.predict_incident_risk("northern_europe", "card")
    assert result["status"] == "unavailable"
    assert result["error"]["code"] == "features_unavailable"
    score.assert_not_called()


def test_invalid_timestamp_or_dataset_never_reaches_cloud(
    prediction_client, monkeypatch
):
    fetch, score = prediction_client
    result = prediction_tool.predict_incident_risk(
        "northern_europe", "card", "2026-10-31T02:00:00"
    )
    assert result["error"]["code"] == "invalid_timestamp"
    monkeypatch.setenv("BQ_DATASET", "unsupported")
    result = prediction_tool.predict_incident_risk("northern_europe", "card")
    assert result["error"]["code"] == "invalid_configuration"
    fetch.assert_not_called()
    score.assert_not_called()
