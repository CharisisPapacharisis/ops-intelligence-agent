"""Cover baseline aggregation and missing native evidence offline."""

from evaluation.summarize_results import aggregate, case_result

CASE = {
    "eval_id": "S001",
    "conversation": [
        {
            "final_response": {"parts": [{"text": "Reference"}]},
            "intermediate_data": {
                "tool_uses": [{"name": "query_ops_data", "args": {}}]
            },
        }
    ],
}


def test_missing_case_is_not_evaluated_and_preserves_reference():
    row = case_result("static", CASE)
    assert row["status"] == "not_evaluated"
    assert row["trajectory_score"] is None
    assert row["fallback_used"] is None
    (turn,) = row["turns"]
    assert turn["actual_tool_calls"] is None
    assert turn["grounding_validation_status"] == "unavailable"
    assert turn["reference_response"] == "Reference"
    assert aggregate([row])["pass_rate"] is None


def test_native_scores_and_event_data_are_consolidated_without_zero_filling():
    row = case_result(
        "static",
        CASE,
        {
            "final_eval_status": 2,
            "overall_eval_metric_results": [
                {
                    "metric_name": "tool_trajectory_avg_score",
                    "score": 1.0,
                    "eval_status": 1,
                },
                {"metric_name": "response_match_score", "score": 0.0, "eval_status": 2},
            ],
            "eval_metric_result_per_invocation": [
                {
                    "actual_invocation": {
                        "invocation_id": "turn-1",
                        "intermediate_data": {
                            "invocation_events": [
                                {
                                    "content": {
                                        "parts": [
                                            {
                                                "function_call": {
                                                    "name": "query_ops_data",
                                                    "args": {
                                                        "region": "northern_europe"
                                                    },
                                                }
                                            }
                                        ]
                                    }
                                }
                            ]
                        },
                    }
                }
            ],
            "session_details": {
                "events": [
                    {
                        "invocation_id": "turn-1",
                        "actions": {
                            "state_delta": {
                                "last_grounding_validation": {
                                    "invocation_id": "turn-1",
                                    "status": "invalid",
                                    "fallback_used": True,
                                }
                            }
                        },
                    }
                ]
            },
        },
    )
    missing = case_result(
        "static",
        CASE,
        {
            "final_eval_status": 1,
            "overall_eval_metric_results": [
                {"metric_name": "response_match_score", "score": 0.0, "eval_status": 3},
            ],
        },
    )
    error = case_result("static", CASE, {"execution_error": "Model invocation failed"})
    totals = aggregate([row, missing, error])
    assert totals["planned_cases"] == 3
    assert totals["actually_evaluated"] == totals["failed_cases"] == 1
    assert totals["execution_errors"] == totals["not_evaluated_cases"] == 1
    assert totals["average_response_match_score"] == 0.0
    assert totals["response_match_scores_available"] == 1
    assert row["fallback_used"] is True
    assert row["turns"][0]["actual_tool_calls"] == [
        {"name": "query_ops_data", "args": {"region": "northern_europe"}}
    ]
