"""Check query scope, observation windows, and BigQuery result handling with stub clients."""

import json
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest
from google.api_core.exceptions import ServiceUnavailable

from agent.tools import bigquery_tool

END = datetime(2026, 10, 31, 0, 15, tzinfo=UTC)
START = END - timedelta(minutes=30)


@pytest.fixture
def bq(monkeypatch):
    for key, value in {
        "GOOGLE_CLOUD_PROJECT": "example-project",
        "BQ_LOCATION": "europe-west1",
        "BQ_DATASET": "ops_live",
        "OPS_EVAL_MODE": "0",
        "BQ_MAX_BYTES_BILLED": "100000",
        "OPS_AS_OF": "2026-10-31T00:19:00Z",
        "EVAL_AS_OF": "2026-10-31T00:15:00Z",
    }.items():
        monkeypatch.setenv(key, value)
    factory = Mock()
    factory.return_value.query.return_value.result.return_value = []
    monkeypatch.setattr(bigquery_tool.bigquery, "Client", factory)
    return factory


def observation(start=START, count=10, failed=2, latency=100, **changes):
    return {
        "region": "northern_europe",
        "channel": "card",
        "window_start": start,
        "window_end": start + timedelta(minutes=15),
        "transaction_count": count,
        "failed_count": failed,
        "avg_latency_ms": latency,
        "baseline_days": 7,
        "complete_baseline_days": 7,
        "baseline_transaction_count": 10_000,
        "baseline_failure_rate": 0.02,
        "baseline_avg_latency_ms": 100.0,
        **changes,
    }


def set_rows(bq, *rows):
    bq.return_value.query.return_value.result.return_value = rows


@pytest.mark.parametrize(
    ("region", "channel", "lookback", "timestamp", "code"),
    [
        ("bad", "card", 60, None, "unsupported_segment"),
        ("all", "bad", 60, None, "unsupported_segment"),
        ("all", "all", 45, None, "invalid_lookback"),
        ("all", "all", 60.0, None, "invalid_lookback"),
        ("all", "all", 60, "2026-10-31T00:00:00", "invalid_timestamp"),
        ("all", "all", 60, "bad", "invalid_timestamp"),
    ],
)
def test_invalid_parameters_do_not_access_cloud(
    bq, region, channel, lookback, timestamp, code
):
    result = bigquery_tool.query_ops_data(region, channel, lookback, timestamp)
    assert result["error"]["code"] == code
    bq.assert_not_called()


def test_utc_alignment_and_weighted_metrics(bq):
    set_rows(bq, observation(), observation(START + timedelta(minutes=15), 90, 3, 200))
    result = bigquery_tool.query_ops_data(
        "northern_europe", "card", 30, "2026-10-31T01:19:00+01:00"
    )
    assert result["status"] == "ok"
    assert result["as_of"] == "2026-10-31T00:19:00+00:00"
    assert result["window_start"] == START.isoformat()
    assert result["window_end"] == END.isoformat()
    (segment,) = result["segments"]
    assert segment["observation_end"] == END.isoformat()
    assert segment["transaction_count"] == 100
    assert segment["failed_count"] == 5
    assert segment["failure_rate"] == pytest.approx(0.05)
    assert segment["failure_rate_ratio"] == pytest.approx(2.5)
    assert segment["weighted_avg_latency_ms"] == pytest.approx(190)
    assert segment["latency_ratio"] == pytest.approx(1.9)
    assert segment["data_completeness"]["baseline_date"] == "2026-10-30"
    assert [row["failure_rate"] for row in segment["observations"]] == [0.2, 3 / 90]
    json.dumps(result, allow_nan=False)

    call = bq.return_value.query.call_args
    sql = call.args[0]
    assert "m.window_start >= @window_start AND m.window_end <= @window_end" in sql
    assert "b.metric_date = DATE(@window_start)" in sql
    assert "metrics_15min" in sql and "baseline_metrics" in sql
    assert "incident_next_30m" not in sql
    config = call.kwargs["job_config"]
    assert config.maximum_bytes_billed == 100_000
    assert {param.name: param.value for param in config.query_parameters} == {
        "window_start": START,
        "window_end": END,
        "region": "northern_europe",
        "channel": "card",
    }


def test_all_segments_keep_their_own_baselines(bq):
    start = END - timedelta(minutes=15)
    set_rows(
        bq,
        observation(start),
        observation(
            start,
            region="western_europe",
            channel="digital_wallet",
            baseline_failure_rate=0.1,
        ),
    )
    result = bigquery_tool.query_ops_data("all", "all", 15)
    segments = {(s["region"], s["channel"]): s for s in result["segments"]}
    assert len(segments) == 9
    assert segments["northern_europe", "card"]["failure_rate_ratio"] == pytest.approx(
        10
    )
    assert segments["western_europe", "digital_wallet"][
        "failure_rate_ratio"
    ] == pytest.approx(2)
    missing = segments["southern_europe", "bank_transfer"]
    assert missing["status"] == "insufficient_data"
    assert missing["transaction_count"] is None
    assert missing["failure_rate"] is None


def test_missing_windows_preserve_partial_observations(bq):
    set_rows(bq, observation())
    (segment,) = bigquery_tool.query_ops_data("northern_europe", "card", 30)["segments"]
    assert segment["status"] == "insufficient_data"
    assert segment["expected_windows"] == 2 and segment["available_windows"] == 1
    assert segment["observation_end"] == (START + timedelta(minutes=15)).isoformat()
    assert segment["data_completeness"]["missing_or_invalid_window_starts"] == [
        (START + timedelta(minutes=15)).isoformat()
    ]
    assert segment["failure_rate"] == 0.2


def test_zero_denominators_are_null(bq):
    start = END - timedelta(minutes=15)
    set_rows(
        bq,
        observation(
            start, 0, 0, None, baseline_failure_rate=0, baseline_avg_latency_ms=0
        ),
    )
    (segment,) = bigquery_tool.query_ops_data("northern_europe", "card", 15)["segments"]
    assert segment["status"] == "insufficient_data"
    assert segment["transaction_count"] == 0
    assert segment["baseline_failure_rate"] == 0
    for key in (
        "failure_rate",
        "failure_rate_ratio",
        "weighted_avg_latency_ms",
        "latency_ratio",
    ):
        assert segment[key] is None


def test_baseline_requires_complete_coverage(bq):
    set_rows(bq, observation(END - timedelta(minutes=15), complete_baseline_days=6))
    (segment,) = bigquery_tool.query_ops_data("northern_europe", "card", 15)["segments"]
    assert segment["status"] == "insufficient_data"
    assert segment["failure_rate"] == 0.2
    assert segment["baseline_failure_rate"] is None
    assert "missing_or_incomplete_baseline" in segment["data_completeness"]["reasons"]


def test_dataset_controls_default_timestamp_and_is_allowlisted(bq, monkeypatch):
    monkeypatch.setenv("BQ_DATASET", "ops_eval_v1")
    result = bigquery_tool.query_ops_data("all", "card")
    assert result["as_of"] == END.isoformat()
    assert result["source"]["dataset"] == "ops_eval_v1"
    assert (
        "`example-project.ops_eval_v1.metrics_15min`"
        in bq.return_value.query.call_args.args[0]
    )
    bq.reset_mock()
    monkeypatch.setenv("BQ_DATASET", "arbitrary_dataset")
    assert (
        bigquery_tool.query_ops_data("all", "card")["error"]["code"]
        == "invalid_configuration"
    )
    bq.assert_not_called()


@pytest.mark.parametrize("as_of", [None, "2026-10-29T02:17:00Z"])
def test_evaluation_mode_pins_dataset_and_respects_case_timestamp(
    bq, monkeypatch, as_of
):
    monkeypatch.setenv("OPS_EVAL_MODE", "1")
    result = bigquery_tool.query_ops_data("northern_europe", "card", as_of=as_of)
    assert result["source"]["dataset"] == "ops_eval_v1"
    assert result["as_of"] == (as_of or "2026-10-31T00:15:00Z").replace("Z", "+00:00")
    sql = bq.return_value.query.call_args.args[0]
    assert "example-project.ops_eval_v1.metrics_15min" in sql
    assert "ops_live" not in sql


def test_query_failure_keeps_exception_details_private(bq):
    bq.return_value.query.side_effect = ServiceUnavailable("private diagnostic detail")
    result = bigquery_tool.query_ops_data("all", "card")
    assert result["error"]["code"] == "bigquery_query_failed"
    assert "private diagnostic" not in json.dumps(result)
