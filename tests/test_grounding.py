"""Regression tests for deterministic validation against session evidence."""

import json

import pytest

from agent.grounding import (
    fallback_response,
    render_supported_claims,
    validate_response,
)

START = "2026-10-31T01:00:00Z"
END = "2026-10-31T02:00:00Z"
SEGMENT = {"region": "northern_europe", "channel": "card"}


@pytest.fixture
def metrics():
    return {
        "evidence_id": "EV-observed",
        "evidence_type": "observed_metrics",
        "tool": "query_ops_data",
        "outcome": "success",
        "status": "ok",
        "source": {"dataset": "ops_live"},
        "scope": {
            **SEGMENT,
            "as_of": END,
            "window_start": START,
            "window_end": END,
            "observation_start": START,
            "observation_end": END,
        },
        "facts": {
            "failure_rate": 0.07,
            "transaction_count": 100,
            "weighted_avg_latency_ms": 190,
        },
        "invocation_id": "turn-1",
    }


def rate(**overrides):
    return {
        "evidence_id": "EV-observed",
        "metric": "failure_rate",
        "value": 0.07,
        "unit": "fraction",
        **overrides,
    }


def incident(status="created", outcome="success"):
    return {
        "evidence_id": "EV-action",
        "evidence_type": "action_result",
        "tool": "create_incident",
        "status": status,
        "outcome": outcome,
        "facts": {"incident_id": "inc-123"},
        "scope": {**SEGMENT, "as_of": END},
        "source": {"service": "firestore"},
        "invocation_id": "turn-1",
    }


@pytest.mark.parametrize(
    ("total", "failed"), [(9, 10), (False, 0), (8, None), (10, -1), (10.5, 2)]
)
def test_derived_count_rejects_invalid_inputs(metrics, total, failed):
    metrics["facts"].update(transaction_count=total, failed_count=failed)
    claim = {
        "evidence_id": "EV-observed",
        "metric": "successful_count",
        "unit": "count",
    }
    result = validate_response({"claims": [claim]}, [metrics])
    assert result["errors"][0]["code"] == "missing_metric"
    assert not result["facts"]


def test_numeric_claim_is_rendered_from_evidence(metrics):
    result = validate_response(
        json.dumps(
            {
                "summary": "The rate is 0.07%.",
                "claims": [
                    rate(observation_timestamp="2026-10-31T03:00:00+01:00"),
                    rate(metric="transaction_count", unit="count", value=100),
                    rate(metric="avg_latency_ms", unit="ms", value=190),
                ],
            }
        ),
        [metrics],
        requested_scope={"dataset": "ops_live", "as_of": END},
    )
    assert (result["status"], result["checked_count"], result["valid_count"]) == (
        "valid",
        3,
        3,
    )
    rendered = render_supported_claims(result)
    for text in (
        "7.00%",
        "100",
        "190.0 ms",
        "Northern Europe",
        "01:00 UTC",
        "02:00 UTC",
        "[EV-observed]",
    ):
        assert text in rendered
    assert "0.07%" not in rendered


@pytest.mark.parametrize(
    ("overrides", "code"),
    [
        ({"value": 0.0007}, "value_mismatch"),
        ({"evidence_id": "EV-missing"}, "invalid_evidence_id"),
        ({"unit": "percent"}, "incorrect_unit"),
        ({"region": "western_europe"}, "scope_mismatch"),
        ({"channel": "digital_wallet"}, "scope_mismatch"),
        ({"observation_timestamp": START}, "scope_mismatch"),
        ({"observation_timestamp": "2026-10-31T02:00:00"}, "invalid_timestamp"),
        ({"value": float("inf")}, "invalid_value"),
        ({"value": float("nan")}, "invalid_value"),
        ({"value": True}, "invalid_value"),
        ({"value": "0.07"}, "invalid_value"),
        (
            {"metric": "transaction_count", "unit": "count", "value": 100.0},
            "invalid_value",
        ),
    ],
)
def test_unsupported_claims_are_excluded(metrics, overrides, code):
    result = validate_response({"claims": [rate(**overrides)]}, [metrics])
    assert result["status"] == "invalid"
    assert result["invalid_count"] == 1
    assert result["errors"][0]["code"] == code
    assert render_supported_claims(result) == ""


def test_duplicate_ids_and_ambiguous_window_are_rejected(metrics):
    duplicate = {**metrics, "scope": {**metrics["scope"], "region": "western_europe"}}
    result = validate_response({"claims": [rate()]}, [metrics, duplicate])
    assert result["errors"][0]["code"] == "ambiguous_evidence"

    mid = "2026-10-31T01:15:00Z"
    observation = {"window_start": START, "window_end": mid, "failure_rate": 0.03}
    metrics["facts"]["observations"] = [observation]
    request = {"claims": [rate(value=0.03, window_start=START, window_end=mid)]}
    assert (
        validate_response(
            request,
            [metrics],
            requested_scope={"window_start": START, "window_end": mid},
        )["status"]
        == "valid"
    )
    assert (
        validate_response({"claims": [rate(value=0.03)]}, [metrics])["status"]
        == "invalid"
    )
    metrics["facts"]["observations"].append(observation)
    assert (
        validate_response(request, [metrics])["errors"][0]["code"] == "ambiguous_window"
    )


def test_failed_and_stale_evidence_are_rejected(metrics):
    request = {"claims": [rate()]}
    stale = validate_response(request, [metrics], requested_scope={"as_of": START})
    assert stale["errors"][0]["code"] == "scope_mismatch"
    metrics.update(outcome="failure", status="insufficient_data")
    assert (
        validate_response(request, [metrics])["errors"][0]["code"]
        == "unsuccessful_evidence"
    )


@pytest.mark.parametrize("score", [0.7, 0.49999999])
def test_risk_rendering_preserves_served_version_horizon_and_limitation(score):
    horizon_end = "2026-10-31T02:30:00Z"
    limitation = "Experimental model trained on synthetic data. The score is not a calibrated probability."
    prediction = {
        "evidence_id": "EV-risk",
        "evidence_type": "predictive_assessment",
        "tool": "predict_incident_risk",
        "status": "ok",
        "outcome": "success",
        "source": {"dataset": "ops_live", "served_model_version_id": "3"},
        "scope": {
            **SEGMENT,
            "prediction_timestamp": END,
            "horizon_start": END,
            "horizon_end": horizon_end,
        },
        "facts": {"risk_score": score, "model_limitation": limitation},
    }
    request = {
        "claims": [
            rate(
                evidence_id="EV-risk",
                metric="incident_risk_score",
                unit="score",
                value=score,
            )
        ]
    }
    result = validate_response(request, [prediction])
    assert result["status"] == "valid"
    rendered = render_supported_claims(result)
    for text in (
        limitation,
        ("<0.5000" if score < 0.5 else "0.7000") + " on a 0–1 scale",
        "Served model version `3`",
        "02:30 UTC",
    ):
        assert text in rendered
    assert "70%" not in rendered


@pytest.mark.parametrize(
    ("status", "outcome", "expected"),
    [
        ("created", "success", "Incident created"),
        ("already_exists", "success", "Incident already exists"),
        ("confirmation_required", "pending", ""),
        ("rejected", "failure", ""),
        ("unknown_outcome", "failure", ""),
    ],
)
def test_actions_require_verified_outcomes(status, outcome, expected):
    claim = {
        "evidence_id": "EV-action",
        "incident_id": "inc-123",
        "status": status if expected else "created",
    }
    result = validate_response({"actions": [claim]}, [incident(status, outcome)])
    if expected:
        assert result["status"] == "valid"
        assert expected in render_supported_claims(result)
        claim["incident_id"] = "inc-other"
        assert (
            validate_response({"actions": [claim]}, [incident(status, outcome)])[
                "errors"
            ][0]["code"]
            == "action_mismatch"
        )
    else:
        assert result["errors"][0]["code"] == "unverified_action"
        assert render_supported_claims(result) == ""


def test_fallback_keeps_scoped_metrics_and_confirmed_action(metrics):
    other = {
        **metrics,
        "evidence_id": "EV-other",
        "scope": {**metrics["scope"], "region": "western_europe"},
    }
    pending = {
        **incident("confirmation_required", "pending"),
        "evidence_id": "EV-pending",
    }
    rendered = fallback_response(
        [metrics, other, pending, incident()],
        requested_scope={
            **SEGMENT,
            "as_of": END,
            "dataset": "ops_live",
            "invocation_id": "turn-1",
        },
    )
    assert "could not be verified" in rendered
    assert "7.00%" in rendered
    assert "Incident created (inc-123)" in rendered
    assert "EV-other" not in rendered
    assert "EV-pending" not in rendered
    assert "7%" not in fallback_response([metrics], requested_scope=SEGMENT)


@pytest.mark.parametrize(
    "response", ["{bad json", "[]", '{"claims":[],"claims":[]}', {"actions": {}}]
)
def test_malformed_response(response):
    result = validate_response(response, [])
    assert result["status"] == "invalid"
    assert result["errors"][0]["code"] == "malformed_response"


def test_no_claims_is_distinct_from_pass():
    assert (
        validate_response({"claims": [], "recommendation": "Monitor."}, [])["status"]
        == "no_applicable_claims"
    )
