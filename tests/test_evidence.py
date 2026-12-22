"""Check evidence provenance, session isolation, and the limits on retained tool results."""

import json
import re
from unittest.mock import Mock

import pytest
from google.adk.sessions.state import State
from google.adk.tools import BaseTool

from agent.evidence import (
    POLICY_TEXT_LIMIT,
    REGISTRY_KEY,
    REGISTRY_LIMIT,
    record_evidence,
)


def context(invocation_id="turn-1"):
    return Mock(
        state=State(value={}, delta={}),
        invocation_id=invocation_id,
        function_call_id="call-1",
        tool_confirmation=None,
    )


def record(name, result, ctx, args=None):
    return record_evidence(
        BaseTool(name=name, description="Test"), args or {}, ctx, result
    )


def test_runbook_snapshot_evidence_identifies_deployment_bundle():
    uri = "bundle://data/runbooks/payment-degradation.md"
    result = record(
        "get_runbook",
        {"status": "ok", "runbook_id": "RB-001", "source_uri": uri, "version": "1.0"},
        context(),
    )
    assert result["evidence"]["source"] == {
        "service": "deployment_bundle",
        "runbook_id": "RB-001",
        "source_uri": uri,
        "version": "1.0",
    }


@pytest.mark.parametrize(
    ("name", "status", "evidence_type", "service"),
    [
        ("query_ops_data", "ok", "observed_metrics", "bigquery"),
        ("predict_incident_risk", "ok", "predictive_assessment", "vertex_ai"),
        ("get_runbook", "ok", "policy", "cloud_storage"),
        ("create_incident", "already_exists", "action_result", "firestore"),
    ],
)
def test_categories_and_unique_application_ids(name, status, evidence_type, service):
    ctx = context()
    result = {"status": status, "evidence": {"evidence_id": "model-controlled"}}
    if name == "create_incident":
        result["incident_id"] = "inc-123"
    first = record(name, result, ctx)["evidence"]
    second = record(name, result, ctx)["evidence"]
    assert re.fullmatch(r"EV-[0-9a-f]{32}", first["evidence_id"])
    assert first["evidence_id"] != second["evidence_id"]
    assert first["evidence_type"] == evidence_type
    assert first["source"]["service"] == service
    assert first["outcome"] == "success"
    assert result["evidence"]["evidence_id"] == "model-controlled"


def test_observed_segments_preserve_metrics_scopes_and_partial_status():
    ctx = context()
    result = {
        "status": "insufficient_data",
        "as_of": "2026-10-31T02:00:00+00:00",
        "segments": [
            {
                "status": "ok",
                "region": "northern_europe",
                "channel": "card",
                "source": {
                    "dataset": "ops_live",
                    "views": ["metrics_15min", "baseline_metrics"],
                },
                "failure_rate": 0.07,
                "observation_end": "2026-10-31T02:00:00+00:00",
                "observations": [{"failed_count": 7, "transaction_count": 100}],
            },
            {
                "status": "insufficient_data",
                "region": "western_europe",
                "channel": "card",
            },
        ],
    }
    enriched = record("query_ops_data", result, ctx)
    assert enriched["status"] == result["status"]
    first, second = ctx.state[REGISTRY_KEY]
    assert first["scope"]["as_of"] == result["as_of"]
    assert first["scope"]["observation_end"] == result["segments"][0]["observation_end"]
    assert first["facts"]["failure_rate"] == 0.07
    assert first["facts"]["observations"][0]["failed_count"] == 7
    assert first["source"]["views"] == ["metrics_15min", "baseline_metrics"]
    assert second["outcome"] == "failure"
    for original, updated in zip(result["segments"], enriched["segments"], strict=True):
        assert {k: v for k, v in updated.items() if k != "evidence"} == original
        assert "evidence" not in original
    json.dumps(ctx.state[REGISTRY_KEY], allow_nan=False)


def test_prediction_keeps_actual_serving_metadata_and_omits_unknown_fields():
    ctx = context()
    result = {
        "status": "ok",
        "risk_score": 0.72,
        "threshold": 0.5,
        "dataset": "ops_eval_v1",
        "served_model_version_id": "3",
        "deployed_model_id": "123",
        "endpoint_id": None,
        "prediction_timestamp": "2026-10-31T02:00:00+00:00",
        "horizon_end": "2026-10-31T02:30:00+00:00",
    }
    enriched = record("predict_incident_risk", result, ctx)
    assert {k: v for k, v in enriched.items() if k != "evidence"} == result
    (saved,) = ctx.state[REGISTRY_KEY]
    assert saved["source"] == {
        "service": "vertex_ai",
        "dataset": "ops_eval_v1",
        "served_model_version_id": "3",
        "deployed_model_id": "123",
    }
    assert saved["scope"]["horizon_end"] == result["horizon_end"]
    assert saved["facts"]["risk_score"] == 0.72
    assert saved["function_call_id"] == "call-1"


def test_policy_content_is_available_and_bounded():
    ctx = context()
    result = {
        "status": "ok",
        "runbook_id": "RB-001",
        "version": "1.0",
        "generation": "42",
        "source_uri": "gs://bucket/runbooks/payment-degradation.md",
        "content": "P1 and P2 criteria. " + "x" * POLICY_TEXT_LIMIT,
    }
    enriched = record("get_runbook", result, ctx)
    (saved,) = ctx.state[REGISTRY_KEY]
    assert saved["source"]["version"] == "1.0"
    assert saved["source"]["generation"] == "42"
    assert saved["facts"]["policy_content"] == result["content"][:POLICY_TEXT_LIMIT]
    assert saved["facts"]["policy_content_truncated"] is True
    assert enriched["content"] == result["content"]


def test_failure_records_code_without_exception_details():
    ctx = context()
    result = {
        "status": "unavailable",
        "error": {"code": "prediction_unavailable", "message": "private SDK details"},
    }
    enriched = record("predict_incident_risk", result, ctx)
    (saved,) = ctx.state[REGISTRY_KEY]
    assert enriched["error"] == result["error"]
    assert saved["status"] == "unavailable"
    assert saved["outcome"] == "failure"
    assert saved["facts"] == {"error_code": "prediction_unavailable"}
    assert "private SDK details" not in json.dumps(saved)


@pytest.mark.parametrize(
    ("result", "outcome"),
    [
        (
            {
                "status": "confirmation_required",
                "proposal": {"incident_id": "candidate"},
            },
            "pending",
        ),
        ({"status": "rejected"}, "failure"),
        (
            {"status": "unknown_outcome", "candidate_incident_id": "candidate"},
            "failure",
        ),
        ({"status": "created"}, "failure"),
        ({"status": "created", "incident_id": "confirmed"}, "success"),
    ],
)
def test_only_verified_action_responses_are_success_evidence(result, outcome):
    ctx = context()
    assert record("create_incident", result, ctx)["evidence"]["outcome"] == outcome
    (saved,) = ctx.state[REGISTRY_KEY]
    assert ("incident_id" in saved["facts"]) == (outcome == "success")


def test_registry_is_bounded_and_isolated_between_sessions():
    first, second = context(), context()
    result = {"status": "ok", "runbook_id": "RB-001"}
    one = record("get_runbook", result, first)["evidence"]["evidence_id"]
    original_registry = first.state[REGISTRY_KEY]
    first.invocation_id = "turn-2"
    for _ in range(REGISTRY_LIMIT):
        record("get_runbook", result, first)
    current = first.state[REGISTRY_KEY]
    assert len(original_registry) == 1
    assert len(current) == REGISTRY_LIMIT
    assert {row["invocation_id"] for row in current} == {"turn-2"}
    assert one not in {row["evidence_id"] for row in current}
    assert REGISTRY_KEY not in second.state
    assert record("adk_request_confirmation", {"confirmed": True}, second) is None
    assert REGISTRY_KEY not in second.state


def test_registry_retains_current_incident_outcome_until_the_next_invocation():
    ctx = context()
    action_id = record(
        "create_incident", {"status": "created", "incident_id": "inc-confirmed"}, ctx
    )["evidence"]["evidence_id"]
    for _ in range(REGISTRY_LIMIT + 1):
        record("get_runbook", {"status": "ok"}, ctx)
    assert len(ctx.state[REGISTRY_KEY]) == REGISTRY_LIMIT
    assert action_id in {row["evidence_id"] for row in ctx.state[REGISTRY_KEY]}
    ctx.invocation_id = "next-turn"
    record("get_runbook", {"status": "ok"}, ctx)
    assert action_id not in {row["evidence_id"] for row in ctx.state[REGISTRY_KEY]}
