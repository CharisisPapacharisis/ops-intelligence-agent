"""Regression checks for the six offline business cases."""

import pytest

from evaluation.business_metrics import (
    _confirmed_creations,
    _valid_reuse,
    score_metric,
    score_tools,
    visible_scope,
)

CLOCK = "2026-10-31T00:00:00Z"


@pytest.mark.parametrize(
    ("metric", "reference", "answer", "expected"),
    [
        (
            "transactions",
            "23 transactions, 0 failures.",
            "- **Transactions** 23",
            "correct",
        ),
        (
            "failures",
            "23 transactions, 0 failures.",
            "- **Failed transactions** 1",
            "incorrect",
        ),
        (
            "failures",
            "23 transactions, 0 failures.",
            "- **Failed transactions** 0",
            "correct",
        ),
        (
            "latency",
            "average latency 114.3 ms vs baseline 113.0 ms.",
            "- **Average latency** 114 ms",
            "correct",
        ),
        (
            "baseline_latency",
            "average latency 114.3 ms vs baseline 113.0 ms.",
            "- **Baseline average latency** 113.0 s",
            "incorrect",
        ),
        (
            "successes",
            "55 transactions succeeded.",
            "No verified evidence matched.",
            "missing",
        ),
        (
            "successes",
            "55 transactions succeeded.",
            "55 transactions succeeded.",
            "correct",
        ),
        (
            "rate",
            "The observed failure rate was 20.29%, not 25%.",
            "- **Failure rate** 25%",
            "incorrect",
        ),
        (
            "rate",
            "The observed failure rate was 20.29%, not 25%.",
            "- **Failure rate** 20.29%",
            "correct",
        ),
        ("rate", "20.29% failure rate.", None, "unscorable"),
        (
            "latency",
            "average latency 114.3 ms vs baseline 113.0 ms.",
            "- **Average latency** unavailable",
            "unscorable",
        ),
    ],
)
def test_selected_metrics_use_delivered_values_and_units(
    metric, reference, answer, expected
):
    assert score_metric(answer, reference, metric)["status"] == expected


def test_b002_checks_delivered_region_channel_and_window():
    reference = "western_europe / digital_wallet, 2026-10-30T19:00:00+00:00 to 2026-10-30T20:00:00+00:00: 72 transactions, 2 failures."
    answer = "**Western Europe · Digital Wallet**\nObservation window 2026-10-30T20:00+01:00 to 2026-10-30T21:00+01:00"
    assert visible_scope(answer, reference) == dict.fromkeys(
        ("region", "channel", "window"), "correct"
    )
    wrong_scope = (
        answer.replace("Western", "Northern")
        .replace("Wallet", "Card")
        .replace("21:00", "22:00")
    )
    assert visible_scope(wrong_scope, reference) == dict.fromkeys(
        ("region", "channel", "window"), "incorrect"
    )
    assert score_metric(answer, reference, "transactions")["status"] == "missing"


def test_correct_metric_bullet_does_not_hide_a_contradictory_sentence():
    """Score the complete delivered answer so a correct bullet cannot mask a conflicting claim."""
    response = "The failure rate is 25%.\n- **Failure rate** 20.29%"
    assert (
        score_metric(response, "20.29% failure rate.", "rate")["status"] == "incorrect"
    )


def test_b001_reuse_requires_verified_prior_evidence_for_same_scope():
    reference = "northern_europe / card, 2026-10-30T23:00:00+00:00 to 2026-10-31T00:00:00+00:00: 69 transactions."
    evidence = "[EV-" + "a" * 32 + "]"
    prior = {
        "actual_response": f"**Northern Europe · Card**\nObservation window 2026-10-30 23:00 UTC to 2026-10-31 00:00 UTC\n{evidence}"
    }
    followup = {
        "actual_response": f"55 transactions succeeded. {evidence}",
        "grounding_validation_status": "valid",
    }
    assert _valid_reuse(prior, followup, reference)
    assert not _valid_reuse(
        prior, {**followup, "grounding_validation_status": "invalid"}, reference
    )
    assert not _valid_reuse(
        prior,
        {
            **followup,
            "actual_response": "**Western Europe · Card**\n"
            + followup["actual_response"],
        },
        reference,
    )


def test_b004_applies_runtime_defaults_and_tracks_extra_calls():
    args = {"region": "northern_europe", "channel": "card"}
    query = {"name": "query_ops_data", "args": args}
    expected = {"name": "query_ops_data", "args": {**args, "lookback_minutes": 60}}
    policy = {"name": "get_runbook", "args": {"runbook_id": "RB-001"}}
    prediction = {"name": "predict_incident_risk", "args": args}
    result = score_tools(
        [query, policy, prediction], [[expected]], ["get_runbook"], [], CLOCK
    )
    assert result["status"] == "correct"
    assert result["optional_calls"] == [policy]
    assert result["unnecessary_calls"] == [prediction]
    wrong = {"name": "query_ops_data", "args": {**args, "lookback_minutes": 30}}
    assert score_tools([wrong], [[expected]], [], [], CLOCK)["status"] == "incorrect"


def test_incident_proposal_is_not_a_confirmed_creation():
    report = {
        "session_details": {
            "events": [
                {
                    "content": {
                        "parts": [
                            {
                                "function_response": {
                                    "name": "create_incident",
                                    "response": {
                                        "status": "confirmation_required",
                                        "incident_id": "proposal",
                                    },
                                }
                            },
                            {
                                "function_response": {
                                    "name": "create_incident",
                                    "response": {
                                        "status": "created",
                                        "incident_id": "inc-confirmed",
                                    },
                                }
                            },
                        ]
                    }
                }
            ]
        }
    }
    assert _confirmed_creations(report) == ["inc-confirmed"]
    assert _confirmed_creations({}) is None
