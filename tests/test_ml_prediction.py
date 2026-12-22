"""Check feature validation and version verification at the Vertex AI prediction boundary."""

import json
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest
from google.api_core.exceptions import ServiceUnavailable
from google.cloud.aiplatform.models import Prediction

from ml import predict
from ml.train import FEATURES

AS_OF = datetime(2026, 10, 31, 2, 7, tzinfo=UTC)
OBSERVED = datetime(2026, 10, 31, 2, tzinfo=UTC)
VECTOR = [100, 0.02, 220, 350, 0.01, 110, 0.015, 160, 2, 2]
MODEL = "projects/example-project/locations/europe-west1/models/123"


@pytest.fixture
def row() -> dict:
    return {
        "prediction_timestamp": OBSERVED,
        **dict(zip(reversed(FEATURES["v2"]), reversed(VECTOR), strict=True)),
    }


def fetch(client, as_of=AS_OF, dataset="ops_live"):
    return predict.fetch_features(
        project="example-project",
        location="EU",
        dataset=dataset,
        region="northern_europe",
        channel="card",
        as_of=as_of,
        max_bytes_billed=100_000,
        client=client,
    )


def client_with(*rows):
    client = Mock()
    client.query.return_value.result.return_value = rows
    return client


def test_query_and_ordered_features(row) -> None:
    client = client_with(row)
    result = fetch(client)
    assert list(result["features"]) == list(FEATURES["v2"])
    assert list(result["features"].values()) == VECTOR
    assert result["prediction_timestamp"] == OBSERVED.isoformat()
    assert result["as_of"] == AS_OF.isoformat()
    assert result["horizon_end"] == (OBSERVED + timedelta(minutes=30)).isoformat()
    call = client.query.call_args
    sql = call.args[0]
    assert "region = @region" in sql and "channel = @channel" in sql
    assert "prediction_timestamp <= @as_of" in sql
    assert "ORDER BY prediction_timestamp DESC" in sql and "LIMIT 1" in sql
    assert "incident_next_30m" not in sql
    assert "northern_europe" not in sql
    config = call.kwargs["job_config"]
    assert config.maximum_bytes_billed == 100_000
    assert {param.name: param.value for param in config.query_parameters} == {
        "region": "northern_europe",
        "channel": "card",
        "as_of": AS_OF,
    }


@pytest.mark.parametrize("value", [None, "0.5", float("nan"), float("inf"), True, 2])
def test_invalid_feature_is_rejected(row, value) -> None:
    row["failure_rate_15m"] = value
    with pytest.raises(predict.PredictionError, match="failure_rate_15m"):
        fetch(client_with(row))


def test_missing_feature_and_missing_observation(row) -> None:
    del row["latency_ratio"]
    with pytest.raises(predict.PredictionError, match="missing latency_ratio"):
        fetch(client_with(row))
    with pytest.raises(predict.PredictionError, match="No feature window"):
        fetch(client_with())


def test_timestamp_validation_and_staleness(row) -> None:
    assert predict.utc_timestamp("2026-10-31T03:07:00+01:00") == AS_OF
    with pytest.raises(ValueError, match="timezone-aware"):
        fetch(client_with(row), AS_OF.replace(tzinfo=None))
    assert fetch(client_with(row), OBSERVED + timedelta(minutes=15))
    with pytest.raises(predict.PredictionError, match="stale"):
        fetch(client_with(row), OBSERVED + timedelta(minutes=15, seconds=1))
    with pytest.raises(predict.PredictionError, match="after the requested"):
        fetch(client_with(row), OBSERVED - timedelta(seconds=1))


def test_bigquery_failure_is_reported() -> None:
    client = client_with()
    client.query.side_effect = ServiceUnavailable("unavailable")
    with pytest.raises(predict.PredictionError, match="BigQuery feature lookup failed"):
        fetch(client)


def score(observation):
    return predict.predict_risk(
        observation,
        project="example-project",
        region="europe-west1",
        endpoint_id="100001",
        model_id="123",
        model_version="v2",
    )


@pytest.fixture
def vertex(monkeypatch):
    sdk = Mock()
    sdk.Model.return_value.version_id = "2"
    monkeypatch.setattr(predict, "aiplatform", sdk)
    return sdk


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("failure_rate_15m", 7),
        ("baseline_failure_rate", 1.01),
        ("failure_rate_60m", -0.01),
        ("avg_latency_ms_15m", -1),
        ("failure_rate_ratio", float("inf")),
    ],
)
def test_direct_prediction_rejects_invalid_features_before_cloud_call(
    row, vertex, name, value
) -> None:
    observation = fetch(client_with(row))
    observation["features"][name] = value
    with pytest.raises(predict.PredictionError, match=name):
        score(observation)
    vertex.Endpoint.assert_not_called()
    vertex.Model.assert_not_called()


@pytest.mark.parametrize(
    ("value", "classification"), [(0.499, "low_risk"), (0.5, "high_risk")]
)
def test_endpoint_request_and_classification(
    row, vertex, value, classification
) -> None:
    vertex.Endpoint.return_value.predict.return_value = Prediction(
        predictions=[value],
        deployed_model_id="555",
        model_resource_name=MODEL,
        model_version_id="2",
    )
    result = score(fetch(client_with(row)))
    vertex.Endpoint.return_value.predict.assert_called_once_with(
        instances=[VECTOR], timeout=30
    )
    vertex.Model.assert_called_once_with(
        MODEL, project="example-project", location="europe-west1", version="v2"
    )
    assert result["risk_score"] == value
    assert result["classification"] == classification
    assert result["requested_model_version"] == "v2"
    assert result["served_model_version_id"] == "2"
    assert result["deployed_model_id"] == "555"
    assert result["inference_latency_ms"] >= 0


def test_unexpected_version_and_endpoint_failure(row, vertex) -> None:
    rpc = vertex.Endpoint.return_value.predict
    rpc.return_value = Prediction(
        predictions=[0.6], deployed_model_id="555", model_version_id="1"
    )
    observation = fetch(client_with(row))
    with pytest.raises(
        predict.PredictionError, match="Unexpected served model version"
    ):
        score(observation)
    rpc.side_effect = ServiceUnavailable("unavailable")
    with pytest.raises(
        predict.PredictionError, match="Vertex AI endpoint prediction failed"
    ):
        score(observation)


@pytest.mark.parametrize("predictions", [[], [float("nan")], [1.01], [[0.3, 0.7]]])
def test_invalid_prediction_is_rejected(row, vertex, predictions) -> None:
    vertex.Endpoint.return_value.predict.return_value = Prediction(predictions, "555")
    with pytest.raises(predict.PredictionError, match="Vertex AI"):
        score(fetch(client_with(row)))


@pytest.mark.parametrize(
    ("dataset", "expected"), [("ops_live", AS_OF), ("ops_eval_v1", OBSERVED)]
)
def test_features_only_uses_configured_as_of(
    row, vertex, monkeypatch, capsys, dataset, expected
) -> None:
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "example-project")
    monkeypatch.setenv("BQ_LOCATION", "EU")
    monkeypatch.setenv("BQ_DATASET", dataset)
    monkeypatch.setenv("BQ_MAX_BYTES_BILLED", "100000")
    monkeypatch.setenv("OPS_AS_OF", AS_OF.isoformat())
    monkeypatch.setenv("EVAL_AS_OF", OBSERVED.isoformat())
    monkeypatch.setattr(predict.bigquery, "Client", Mock(return_value=client_with(row)))
    predict.main(
        ["--region", "northern_europe", "--channel", "card", "--features-only"]
    )
    assert json.loads(capsys.readouterr().out)["as_of"] == expected.isoformat()
    vertex.Endpoint.assert_not_called()
    vertex.Model.assert_not_called()
