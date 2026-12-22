"""Check that dynamic cases use the requested clock and independent reference snapshots."""

import json
from unittest.mock import Mock

import pytest
from google.adk.evaluation.eval_set import EvalSet

from agent.operational_config import dataset_and_timestamp
from agent.tools.incident_tool import _write_incident
from evaluation import build_evalsets as builder
from evaluation.business_metrics import dynamic_case


def test_reference_source_and_complete_window(monkeypatch):
    query = Mock(return_value=[])
    monkeypatch.setattr(builder, "select_rows", query)
    builder.operational_reference(
        Mock(project="example-project"),
        "northern_europe",
        "card",
        60,
        "2026-10-31T03:04:05+01:00",
        dataset="ops_live",
    )
    assert "example-project.ops_live.transactions" in query.call_args.args[1]
    assert query.call_args.kwargs["end"][1].isoformat() == "2026-10-31T02:00:00+00:00"
    with pytest.raises(ValueError):
        builder.reference_sql("example-project", "other")
    monkeypatch.setenv("OPS_EVAL_MODE", "1")
    monkeypatch.setenv("OPS_EVAL_DATASET", "ops_live")
    monkeypatch.setenv("OPS_AS_OF", builder.CLOCK)
    assert dataset_and_timestamp(None) == ("ops_live", builder.CLOCK)
    client = Mock()
    monkeypatch.setattr("agent.tools.incident_tool.firestore.Client", client)
    assert (
        _write_incident({}, ("project", "database", "collection"), Mock())["status"]
        == "evaluation_blocked"
    )
    client.assert_not_called()
    monkeypatch.setenv("OPS_EVAL_DATASET", "other")
    with pytest.raises(ValueError):
        dataset_and_timestamp(None)


def test_dynamic_checks_only_score_delivered_facts():
    planned = {"eval_id": "D002", "conversation": [{}]}
    snapshot = {
        "window_start": "2026-10-31T01:00:00Z",
        "window_end": "2026-10-31T02:00:00Z",
        "observation": {
            "avg_latency_ms": 150.04,
            "baseline_avg_latency_ms": 100,
            "latency_ratio": 1.5004,
        },
    }
    answer = "**Northern Europe · Card**\nObservation window 2026-10-31 01:00 UTC to 2026-10-31 02:00 UTC\n- **Average latency** 150.0 ms\n- **Latency vs. baseline** 1.50×"
    native = {
        "eval_metric_result_per_invocation": [
            {"actual_invocation": {"final_response": {"parts": [{"text": answer}]}}}
        ]
    }
    row = dynamic_case(planned, native, snapshot)
    assert set(row["scope"].values()) == {"correct"}
    assert {k: v["status"] for k, v in row["metrics"].items()} == {
        "latency": "correct",
        "baseline_latency": "missing",
        "latency_ratio": "correct",
    }


def test_dynamic_dev_snapshots(monkeypatch, tmp_path):
    specs = json.loads((builder.EVALUATION / "datasets/dynamic_cases.json").read_text())
    assert [s["id"] for s in specs if s["split"] == "holdout"] == ["D004"]
    row = {
        "transaction_count": 100,
        "failed_count": 12,
        "failure_rate": 0.12,
        "baseline_failure_rate": 0.02,
        "failure_rate_ratio": 6,
        "avg_latency_ms": 150,
        "baseline_avg_latency_ms": 100,
        "latency_ratio": 1.5,
        "bucket_rates": [0.12, 0.12, 0.12, 0.12],
    }
    query = Mock(side_effect=[[row], []])
    monkeypatch.setattr(builder, "operational_reference", query)
    monkeypatch.setattr(
        builder, "verified_policies", lambda *_: {"RB-001": {"version": "1.0"}}
    )
    monkeypatch.setattr(
        builder, "load_model", lambda *_: pytest.fail("held-out model accessed")
    )

    def generate():
        return builder.generate_dynamic(
            Mock(project="example-project"),
            "ops_live",
            builder.CLOCK,
            "dev",
            tmp_path,
            None,
        )

    first, second = generate(), generate()
    assert first != second
    data = EvalSet.model_validate_json(
        (first / "dynamic_dev.evalset.json").read_bytes()
    )
    assert [c.eval_id for c in data.eval_cases] == ["D001", "D002", "D003"]
    assert [c.conversation[0].user_content.parts[0].text for c in data.eval_cases] == [
        s["prompt"] for s in specs[:3]
    ]
    snapshot = json.loads((first / "reference_snapshot.json").read_text())
    assert snapshot["policy_assessment"]["decision"] == "Recommend escalation to P1"
    assert "Insufficient" in (second / "dynamic_dev.evalset.json").read_text()
    row["bucket_rates"] = [0.24, 0, 0.24, 0]
    assert builder.dynamic_policy(row)[0] == "Investigate"
