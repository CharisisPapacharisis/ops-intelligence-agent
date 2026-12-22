"""Verify final-response replacement and ADK event delivery without live Gemini."""

import asyncio
import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from google.adk.agents import Agent
from google.adk.agents.run_config import RunConfig, StreamingMode
from google.adk.models import LlmResponse
from google.adk.models.base_llm import BaseLlm
from google.adk.runners import InMemoryRunner
from google.adk.sessions.state import State
from google.adk.tools import BaseTool
from google.genai import types

from agent.evidence import REGISTRY_KEY, record_evidence
from agent.grounding_callbacks import (
    use_complete_model_responses,
    validate_final_answer,
)
from evaluation.summarize_results import grounding_by_turn

EVIDENCE_ID = "EV-" + "a" * 32
END = "2026-10-31T02:00:00Z"


def _record(invocation_id="current"):
    return {
        "evidence_id": EVIDENCE_ID,
        "tool": "query_ops_data",
        "evidence_type": "observed_metrics",
        "outcome": "success",
        "status": "ok",
        "source": {"dataset": "ops_live"},
        "scope": {
            "region": "northern_europe",
            "channel": "card",
            "observation_end": END,
        },
        "facts": {"failure_rate": 0.07},
        "invocation_id": invocation_id,
    }


def _context(*records, user_text="What is the latest failure rate?"):
    return Mock(
        invocation_id="current",
        user_content=types.Content(
            role="user", parts=[types.Part.from_text(text=user_text)]
        ),
        state=State(value={REGISTRY_KEY: list(records)}, delta={}),
    )


def _claim(**overrides):
    return {
        "evidence_id": EVIDENCE_ID,
        "metric": "failure_rate",
        "value": 0.07,
        "unit": "fraction",
        "region": "northern_europe",
        "channel": "card",
        "observation_timestamp": END,
        **overrides,
    }


def _response(*parts, partial=False):
    return LlmResponse(
        content=types.Content(role="model", parts=list(parts)), partial=partial
    )


def _validate(context, answer):
    text = answer if isinstance(answer, str) else json.dumps(answer)
    return validate_final_answer(context, _response(types.Part.from_text(text=text)))


def test_final_claim_is_replaced_with_deterministic_text():
    context = _context(_record())
    response = _validate(context, {"claims": [_claim()], "recommendation": "monitor"})
    assert "- **Failure rate** 7.00%" in response.content.parts[0].text
    assert EVIDENCE_ID in response.content.parts[0].text
    assert "### Recommendation" not in response.content.parts[0].text
    assert context.state.get("last_grounding_validation") == {
        "invocation_id": "current",
        "status": "valid",
        "checked_count": 1,
        "valid_count": 1,
        "invalid_count": 0,
        "error_codes": [],
        "fallback_used": False,
    }


@pytest.mark.parametrize("value", [0.07, 0.93])
def test_diagnostics_capture_only_answer_text_without_changing_output(
    monkeypatch, value
):
    context = _context(_record())
    context.session.id = "test-session"
    draft = json.dumps({"claims": [_claim(value=value)]})
    response = _response(
        types.Part(text="Hidden reasoning", thought=True),
        types.Part.from_text(text=draft),
    )
    monkeypatch.setenv("OPS_EVAL_DIAGNOSTICS", "1")
    monkeypatch.setenv("OPS_EVAL_MODE", "0")
    without_capture = validate_final_answer(context, response)
    assert "answer_draft" not in context.state["last_grounding_validation"]

    monkeypatch.setenv("OPS_EVAL_MODE", "1")
    with_capture = validate_final_answer(context, response)
    assert with_capture == without_capture
    diagnostic = context.state["last_grounding_validation"]
    assert diagnostic["session_id"] == "test-session"
    assert diagnostic["invocation_id"] == "current"
    assert diagnostic["answer_draft"] == draft
    assert diagnostic["rendered_answer"] == with_capture.content.parts[0].text
    assert diagnostic["fallback_used"] == (value == 0.93)
    assert diagnostic["error_codes"] == (["value_mismatch"] if value == 0.93 else [])
    assert "Hidden reasoning" not in json.dumps(diagnostic)


@pytest.mark.parametrize(
    ("draft", "status"),
    [("Authorization: Bearer synthetic-secret", "withheld"), ("x" * 9000, "truncated")],
)
def test_diagnostics_withhold_sensitive_text_and_bound_the_draft(
    monkeypatch, draft, status
):
    monkeypatch.setenv("OPS_EVAL_MODE", "1")
    monkeypatch.setenv("OPS_EVAL_DIAGNOSTICS", "1")
    context = _context(_record())
    context.session.id = "test-session"
    _validate(context, draft)
    diagnostic = context.state["last_grounding_validation"]
    assert diagnostic["answer_draft_capture_status"] == status
    expected = None if status == "withheld" else draft[:8192]
    assert diagnostic["answer_draft"] == expected


def test_fenced_operational_answer_groups_metrics_and_cites_the_window_once():
    record = _record()
    record["scope"].update(window_start="2026-10-31T01:00:00Z", window_end=END)
    record["facts"].update(
        failure_rate=0.0723456,
        transaction_count=1234,
        weighted_avg_latency_ms=198.3489,
        failure_rate_ratio=2.345678,
        baseline_failure_rate=0.031,
    )
    context = _context(record)
    payload = json.dumps(
        {
            "claims": [
                _claim(value=0.0723456),
                _claim(metric="transaction_count", unit="count", value=1234),
                _claim(metric="avg_latency_ms", unit="ms", value=198.3489),
                _claim(metric="failure_rate_ratio", unit="ratio", value=2.345678),
            ]
        }
    )
    rendered = _validate(context, f"```json\n{payload}\n```").content.parts[0].text
    assert rendered.startswith("### Observed evidence\n\n**Northern Europe · Card**")
    assert rendered.count(EVIDENCE_ID) == rendered.count("02:00 UTC") == 1
    assert rendered.count("`ops_live`") == 1
    for metric in ("7.23%", "1,234", "198.3 ms", "2.35×"):
        assert metric in rendered
    assert "Baseline failure rate" not in rendered
    assert not context.state["last_grounding_validation"]["fallback_used"]


@pytest.mark.parametrize(
    ("overrides", "error"),
    [
        ({}, None),
        ({"value": 0.1544}, "value_mismatch"),
        ({"observation_timestamp": END}, "scope_mismatch"),
        ({"window_start": END, "window_end": "2026-10-31T02:30:00Z"}, "scope_mismatch"),
        ({"served_model_version_id": "v2"}, "unsupported_claim_fields"),
    ],
)
def test_predictive_answer_uses_the_tool_observation_and_renders_the_score(
    overrides, error
):
    context = _context()
    context.function_call_id = "prediction-call"
    tool_result = {
        "status": "ok",
        "region": "northern_europe",
        "channel": "card",
        "as_of": END,
        "prediction_timestamp": "2026-10-31T01:45:00Z",
        "horizon_start": "2026-10-31T01:45:00Z",
        "horizon_end": "2026-10-31T02:15:00Z",
        "risk_score": 0.1544386148452759,
        "served_model_version_id": "3",
        "dataset": "ops_live",
    }
    evidence = record_evidence(
        BaseTool(name="predict_incident_risk", description="Mock prediction"),
        {},
        context,
        tool_result,
    )["evidence"]
    claim = _claim(
        evidence_id=evidence["evidence_id"],
        observation_timestamp=evidence["scope"]["observation_timestamp"],
        metric="incident_risk_score",
        unit="score",
        value=tool_result["risk_score"],
    )
    claim.update(overrides)
    rendered = _validate(context, {"claims": [claim]}).content.parts[0].text
    assert "### Predictive assessment" in rendered
    assert "0.1544 on a 0–1 scale" in rendered
    assert "01:45 UTC" in rendered and "02:15 UTC" in rendered
    assert "Requested as of 2026-10-31 02:00 UTC" in rendered
    assert "does not cover the full 30 minutes after that time" in rendered
    assert "Served model version `3`" in rendered
    assert "not a calibrated probability" in rendered
    assert rendered.count(evidence["evidence_id"]) == 1
    diagnostic = context.state["last_grounding_validation"]
    assert diagnostic["fallback_used"] == (error is not None)
    assert diagnostic["error_codes"] == ([error] if error else [])


def test_incomplete_scope_is_counted_as_an_invalid_claim():
    context = _context(_record())
    claim = _claim()
    del claim["observation_timestamp"]
    _validate(context, {"claims": [claim]})
    result = context.state["last_grounding_validation"]
    assert result["invalid_count"] == 1
    assert result["valid_count"] == 0
    assert result["error_codes"] == ["missing_claim_scope"]


@pytest.mark.parametrize("error_code", [None, "MODEL_ERROR"])
def test_empty_or_failed_model_answer_still_reports_confirmed_incident(error_code):
    """Report the verified tool outcome even when the final model turn supplies no usable answer."""
    context = _context(
        {
            "evidence_id": "EV-incident",
            "tool": "create_incident",
            "evidence_type": "action_result",
            "status": "created",
            "outcome": "success",
            "source": {"service": "firestore"},
            "scope": {},
            "facts": {"incident_id": "inc-confirmed"},
            "invocation_id": "current",
        }
    )
    response = validate_final_answer(context, LlmResponse(error_code=error_code))
    assert response.error_code is None
    assert "Incident created (inc-confirmed)" in response.content.parts[0].text
    assert context.state["last_grounding_validation"]["fallback_used"]


@pytest.mark.parametrize(
    ("answer", "code"),
    [
        ({"claims": [_claim(value=0.93)]}, "value_mismatch"),
        ({"claims": [_claim(evidence_id="EV-missing")]}, "invalid_evidence_id"),
        ("The failure rate is 93%.", "malformed_response"),
        (
            'The rate is 93%.\n```json\n{"claims": []}\n```',
            "malformed_response",
        ),
        ({"claims": []}, "missing_claims"),
        (
            {"claims": [_claim()], "recommendation": "An incident was just created."},
            "unsupported_qualitative_value",
        ),
    ],
)
def test_invalid_operational_answer_uses_safe_fallback(answer, code):
    record = _record()
    record["facts"]["weighted_avg_latency_ms"] = 197.89123
    context = _context(record)
    response = _validate(context, answer)
    text = response.content.parts[0].text
    assert "could not be verified" in text
    assert "7.00%" in text
    assert "93%" not in text
    assert "just created" not in text
    assert "Average latency" not in text
    assert context.state["last_grounding_validation"]["fallback_used"]
    assert code in context.state["last_grounding_validation"]["error_codes"]
    if code == "malformed_response":
        assert context.state["last_grounding_validation"][
            "malformed_response_reason"
        ].startswith("JSON parsing failed")


@pytest.mark.parametrize(
    ("name", "tool_result", "metric", "unit"),
    [
        (
            "query_ops_data",
            {"status": "insufficient_data", "failed_count": None, "failure_rate": None},
            "failed_count",
            "count",
        ),
        (
            "predict_incident_risk",
            {"status": "unavailable", "error": {"code": "prediction_unavailable"}},
            "incident_risk_score",
            "score",
        ),
    ],
)
def test_missing_tool_data_does_not_authorize_zero_claim(
    name, tool_result, metric, unit
):
    context = _context()
    context.function_call_id = "tool-call"
    evidence = record_evidence(
        BaseTool(name=name, description="Mock tool"),
        {"region": "northern_europe", "channel": "card"},
        context,
        tool_result,
    )["evidence"]
    assert evidence["outcome"] == "failure"

    answer = (
        _validate(
            context,
            {
                "claims": [
                    _claim(
                        evidence_id=evidence["evidence_id"],
                        metric=metric,
                        unit=unit,
                        value=0,
                    )
                ]
            },
        )
        .content.parts[0]
        .text
    )
    result = context.state["last_grounding_validation"]
    assert result["error_codes"] == ["unsuccessful_evidence"]
    assert result["valid_count"] == 0
    assert result["fallback_used"]
    assert "### Limitations" in answer
    assert "northern_europe, card" in answer
    assert "No verified evidence matched" not in answer


def test_greeting_passes_without_claims_with_history():
    context = _context(_record("earlier"), user_text="Hi!")
    assert _validate(context, "Hello!") is None
    assert (
        context.state["last_grounding_validation"]["status"] == "no_applicable_claims"
    )


def test_intermediate_call_is_preserved_and_partial_text_is_hidden():
    context = _context()
    call = types.Part.from_function_call(name="query_ops_data", args={})
    assert validate_final_answer(context, _response(call)) is None
    mixed = validate_final_answer(
        context, _response(types.Part.from_text(text="Unvalidated details"), call)
    )
    assert mixed.content.parts == [call]
    fragment = validate_final_answer(
        context,
        _response(types.Part.from_text(text="Unvalidated fragment"), partial=True),
    )
    assert fragment.content is None
    assert "last_grounding_validation" not in context.state


def test_previous_evidence_requires_explicit_historical_reference(monkeypatch):
    monkeypatch.setenv("OPS_EVAL_MODE", "0")
    monkeypatch.setenv("BQ_DATASET", "ops_live")
    context = _context(_record("earlier"))
    response = _validate(context, {"claims": [_claim()]})
    assert "7.00%" not in response.content.parts[0].text
    assert context.state["last_grounding_validation"]["error_codes"] == [
        "invalid_evidence_id"
    ]
    referenced = _context(
        _record("earlier"), user_text=f"Use evidence [{EVIDENCE_ID}]."
    )
    response = _validate(referenced, {"claims": [_claim()]})
    assert "7.00%" in response.content.parts[0].text


@pytest.mark.parametrize(
    "change",
    [
        "reuse",
        "those_transactions",
        "refresh",
        "wrong_window",
        "subwindow_with_policy",
        "wrong_region",
        "wrong_channel",
        "new_scope",
        "other_session",
        "other_dataset",
    ],
)
def test_same_observation_followup(monkeypatch, change):
    monkeypatch.setenv("OPS_EVAL_MODE", "0")
    monkeypatch.setenv("BQ_DATASET", "ops_live")
    record = _record()
    record["scope"].update(window_start="2026-10-31T01:00:00Z", window_end=END)
    record["facts"].update(transaction_count=81, failed_count=9)
    context = _context(record)
    _validate(context, {"claims": [_claim()]})
    context.invocation_id = "next"
    question = "Using that same observation, how many transactions succeeded and how did performance compare with baseline?"
    if change == "those_transactions":
        question = "How many of those transactions succeeded?"
    claim = _claim(metric="successful_count", unit="count")
    del claim["value"]
    if change in {
        "refresh",
        "wrong_window",
        "wrong_region",
        "wrong_channel",
        "subwindow_with_policy",
    }:
        refreshed = {
            **record,
            "scope": dict(record["scope"]),
            "invocation_id": "next",
            "evidence_id": "EV-refreshed",
        }
        if change == "wrong_window":
            refreshed["scope"]["window_start"] = "2026-10-31T01:45:00Z"
        elif change == "wrong_region":
            refreshed["scope"]["region"] = claim["region"] = "western_europe"
        elif change == "wrong_channel":
            refreshed["scope"]["channel"] = claim["channel"] = "digital_wallet"
        context.state[REGISTRY_KEY] = [refreshed]
        claim["evidence_id"] = refreshed["evidence_id"]
        if change == "subwindow_with_policy":
            claim.update(window_start="2026-10-31T01:45:00Z", window_end=END)
            refreshed["facts"]["observations"] = [
                {
                    "window_start": claim["window_start"],
                    "window_end": END,
                    "transaction_count": 10,
                    "failed_count": 1,
                }
            ]
            context.state[REGISTRY_KEY] = [
                refreshed,
                {**_policy_record(), "invocation_id": "next"},
            ]
    elif change == "new_scope":
        question = "Now give me the current Western European digital wallet counts."
    elif change == "other_session":
        context = _context()
    elif change == "other_dataset":
        monkeypatch.setenv("BQ_DATASET", "ops_eval_v1")
    context.user_content = types.Content(
        role="user", parts=[types.Part.from_text(text=question)]
    )
    text = _validate(context, {"claims": [claim]}).content.parts[0].text
    if change in {"reuse", "refresh", "those_transactions"}:
        assert "**Successful transactions** 72" in text and claim["evidence_id"] in text
        assert context.state["last_grounding_validation"]["status"] == "valid"
        assert (
            context.state["last_operational_observation"]["evidence_id"]
            == claim["evidence_id"]
        )
    elif change == "subwindow_with_policy":
        assert "**Successful transactions** 9" not in text
        assert (
            "scope_mismatch"
            in context.state["last_grounding_validation"]["error_codes"]
        )
    else:
        assert "Successful transactions" not in text


def _policy_record():
    return {
        "evidence_id": "EV-policy",
        "tool": "get_runbook",
        "evidence_type": "policy",
        "outcome": "success",
        "status": "ok",
        "source": {"runbook_id": "RB-001", "version": "1.0"},
        "scope": {},
        "facts": {
            "policy_content": (
                Path(__file__).resolve().parents[1]
                / "data/runbooks/payment-degradation.md"
            ).read_text(encoding="utf-8")
        },
        "invocation_id": "current",
    }


def test_policy_only_needs_no_claims_and_repairs_bad_policy_draft(monkeypatch):
    context = _context(
        _policy_record(), user_text="What are the P2 escalation requirements?"
    )
    context.session.id = "local-reproduction"
    monkeypatch.setenv("OPS_EVAL_MODE", "1")
    monkeypatch.setenv("OPS_EVAL_DIAGNOSTICS", "1")
    for draft in (
        {"claims": []},
        {"policy_assessment": {"made_up": "Escalate after one failure."}},
    ):
        text = _validate(context, draft).content.parts[0].text
        assert "RB-001 version 1.0 [EV-policy]" in text
        assert "At least 50 transactions" in text and "two consecutive" in text
        assert "P1 incident" not in text and "one failure" not in text
        assert context.state["last_grounding_validation"]["answer_draft"] == json.dumps(
            draft
        )


def test_policy_answer_labels_snapshot_source():
    policy = _policy_record()
    policy["source"]["service"] = "deployment_bundle"
    context = _context(policy, user_text="What are the P1 conditions in RB-001?")
    text = _validate(context, {"claims": []}).content.parts[0].text
    assert "RB-001 version 1.0 (deployment snapshot) [EV-policy]" in text
    assert "3.4 P1 incident" in text


def test_combined_preserves_verified_sections():
    context = _context(_policy_record(), _record(), user_text="Should we escalate?")
    text = (
        _validate(context, {"claims": [_claim()], "limitations": ["Invented 98%"]})
        .content.parts[0]
        .text
    )
    assert "7.00%" in text and "### Policy requirements" in text
    assert "98%" not in text and "does not establish escalation eligibility" in text


@pytest.mark.parametrize(
    ("rate", "latency", "expected"),
    [
        (0.12, 1, "Recommend escalation to P1"),
        (0.08, 1, "Recommend escalation to P2"),
        (0.01, 3, "Investigate the affected segment"),
        (0.01, 1, "Continue monitoring based on the observed hour"),
    ],
)
def test_policy_assessment_survives_malformed_draft(rate, latency, expected):
    observed = _record()
    observed["facts"].update(
        transaction_count=120,
        failure_rate=rate,
        failure_rate_ratio=rate / 0.02,
        baseline_failure_rate=0.02,
        latency_ratio=latency,
        expected_windows=4,
        available_windows=4,
        observations=[
            {"window_start": str(i), "window_end": str(i + 1), "failure_rate": rate}
            for i in range(4)
        ],
    )
    context = _context(
        _policy_record(),
        observed,
        user_text="Investigate these payments and recommend an action.",
    )
    text = _validate(context, "Malformed draft").content.parts[0].text
    assert expected in text
    assert "Consecutive degraded windows" in text and "| P1 | P2 |" in text
    assert EVIDENCE_ID in text and "EV-policy" in text


def test_causal_question_preserves_uncertainty_during_fallback():
    context = _context(
        _record(), user_text="Is a network outage the cause of the failures?"
    )
    text = _validate(context, "The network is down").content.parts[0].text
    assert "does not establish a root cause" in text and "7.00%" in text
    assert "The network is down" not in text


def test_missing_hour_is_reported_without_claims():
    record = _record()
    record.update(status="insufficient_data", outcome="failure")
    record["scope"].update(
        window_start="2026-11-20T13:00:00Z", window_end="2026-11-20T14:00:00Z"
    )
    record["facts"] = {"data_completeness": {"reasons": ["no_operational_data"]}}
    context = _context(record)
    text = _validate(context, {"claims": []}).content.parts[0].text
    assert "13:00:00Z to 2026-11-20T14:00:00Z" in text and "counts" in text
    assert (
        "northern_europe, card" in text
        and not context.state["last_grounding_validation"]["fallback_used"]
    )


def test_observation_survives_unavailable_prediction():
    context = _context(_record())
    context.function_call_id = "prediction"
    record_evidence(
        BaseTool(name="predict_incident_risk", description="mock"),
        {"region": "northern_europe", "channel": "card"},
        context,
        {"status": "unavailable", "error": {"code": "prediction_unavailable"}},
    )
    text = _validate(context, {"claims": [_claim()]}).content.parts[0].text
    assert "7.00%" in text and "Predictive risk is unavailable" in text
    assert "Experimental incident risk score" not in text


def query_ops_data() -> dict:
    """Return local fixture metrics."""
    record = _record()
    return {
        "status": "ok",
        "segments": [
            {
                "status": "ok",
                **record["scope"],
                **record["facts"],
                "source": record["source"],
            }
        ],
    }


class FixtureModel(BaseLlm):
    """Provide one tool call and a malformed answer through the ADK runner."""

    calls: int = 0

    async def generate_content_async(self, llm_request, stream=False):
        assert stream is False
        self.calls += 1
        if self.calls == 1:
            yield _response(
                types.Part.from_function_call(name="query_ops_data", args={})
            )
        else:
            yield _response(types.Part.from_text(text="Unvalidated 93%"), partial=True)
            yield _response(types.Part.from_text(text="The failure rate is 93%."))


def test_runner_never_emits_unvalidated_model_text(monkeypatch):
    monkeypatch.setenv("OPS_EVAL_MODE", "1")
    monkeypatch.setenv("OPS_EVAL_DIAGNOSTICS", "1")

    async def exercise():
        runner = InMemoryRunner(
            agent=Agent(
                name="grounding_test_agent",
                model=FixtureModel(model="test-model"),
                tools=[query_ops_data],
                before_model_callback=use_complete_model_responses,
                after_model_callback=validate_final_answer,
                after_tool_callback=record_evidence,
            )
        )
        session = await runner.session_service.create_session(
            app_name=runner.app_name, user_id="tester"
        )
        events = [
            event
            async for event in runner.run_async(
                user_id=session.user_id,
                session_id=session.id,
                new_message=types.Content(
                    role="user",
                    parts=[types.Part.from_text(text="Latest failure rate?")],
                ),
                run_config=RunConfig(streaming_mode=StreamingMode.SSE),
            )
        ]
        assert any(event.get_function_calls() for event in events)
        assert any(event.get_function_responses() for event in events)
        visible = [
            part.text
            for event in events
            if event.content
            for part in event.content.parts
            if part.text
        ]
        assert any("7.00%" in text for text in visible)
        assert all("93%" not in text for text in visible)
        stored = await runner.session_service.get_session(
            app_name=runner.app_name, user_id=session.user_id, session_id=session.id
        )
        (diagnostic,) = grounding_by_turn(stored.model_dump(mode="json")).values()
        assert diagnostic["fallback_used"]
        assert diagnostic["answer_draft"] == "The failure rate is 93%."
        assert diagnostic["rendered_answer"] in visible
        assert diagnostic["session_id"] == session.id
        assert any(
            event.actions.state_delta.get("last_grounding_validation") == diagnostic
            for event in stored.events
        )

    asyncio.run(exercise())
