"""Consolidate native ADK development results without running evaluations."""

import argparse
import csv
import json
from collections import Counter
from pathlib import Path
from statistics import mean

from google.adk.evaluation.eval_metrics import EvalStatus

EVALUATION = Path(__file__).resolve().parent
METRICS = {
    "trajectory_score": "tool_trajectory_avg_score",
    "response_match_score": "response_match_score",
}


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def status_name(value):
    """Read ADK's persisted numeric status or its named equivalent."""
    if value is None:
        return None
    if isinstance(value, str) and not value.isdecimal():
        return value.lower()
    return EvalStatus(int(value)).name.lower()


def response_text(invocation):
    response = invocation.get("final_response")
    if response is None:
        return None
    return "\n".join(
        part["text"]
        for part in response.get("parts", [])
        if part.get("text") is not None
    )


def tool_calls(invocation):
    data = invocation.get("intermediate_data") or {}
    if "invocation_events" in data:
        calls = [
            part["function_call"]
            for event in data["invocation_events"]
            for part in (event.get("content") or {}).get("parts", [])
            if part.get("function_call")
        ]
    else:
        calls = data.get("tool_uses")
    if calls is None:
        return None
    return [{"name": call["name"], "args": call.get("args")} for call in calls]


def grounding_by_turn(session):
    """Index captured state deltas by invocation, never by answer wording."""
    records = {}
    for event in session.get("events", []):
        delta = (event.get("actions") or {}).get("state_delta") or {}
        record = delta.get("last_grounding_validation")
        if record and event.get("invocation_id"):
            invocation_id = event["invocation_id"]
            if record.get("invocation_id") in (None, invocation_id):
                records[invocation_id] = record
    last = (session.get("state") or {}).get("last_grounding_validation")
    if last and last.get("invocation_id"):
        records.setdefault(last["invocation_id"], last)
    return records


def case_result(category, planned, result=None):
    """Normalize one planned case, retaining ordered turns and unavailable fields."""
    raw = result or {}
    session = raw.get("session_details") or {}
    metrics = {
        entry["metric_name"]: entry
        for entry in raw.get("overall_eval_metric_results") or []
    }
    scores = {
        field: metrics[name].get("score")
        if name in metrics
        and status_name(metrics[name].get("eval_status")) in {"passed", "failed"}
        else None
        for field, name in METRICS.items()
    }
    native_status = status_name(raw.get("final_eval_status"))
    error = raw.get("execution_error") or raw.get("error_message")
    if not error and native_status not in {"passed", "failed"}:
        error = next(
            (
                event.get("error_message") or event["error_code"]
                for event in reversed(session.get("events", []))
                if event.get("error_code")
            ),
            None,
        )
    if error:
        status = "execution_error"
    elif native_status in {"passed", "failed"} and all(
        score is not None for score in scores.values()
    ):
        status = native_status
    else:
        status = "not_evaluated"

    invocations = raw.get("eval_metric_result_per_invocation") or []
    diagnostics = grounding_by_turn(session)
    turns = []
    for index, definition in enumerate(planned["conversation"]):
        invocation = invocations[index] if index < len(invocations) else {}
        expected = invocation.get("expected_invocation") or definition
        actual = invocation.get("actual_invocation") or {}
        validation = diagnostics.get(actual.get("invocation_id"), {})
        turns.append(
            {
                "expected_tool_calls": tool_calls(expected),
                "actual_tool_calls": tool_calls(actual),
                "reference_response": response_text(expected),
                "actual_response": response_text(actual),
                "grounding_validation_status": validation.get("status", "unavailable"),
                "fallback_used": validation.get("fallback_used"),
                "grounding_error_codes": validation.get("error_codes"),
                "malformed_response_reason": validation.get(
                    "malformed_response_reason"
                ),
            }
        )

    grounding_statuses = {turn["grounding_validation_status"] for turn in turns}
    fallback = [turn["fallback_used"] for turn in turns]
    return {
        "case_id": planned["eval_id"],
        "category": category,
        "status": status,
        "native_status": native_status,
        **scores,
        "execution_error": error,
        "grounding_validation_status": grounding_statuses.pop()
        if len(grounding_statuses) == 1
        else "mixed",
        "fallback_used": True
        if True in fallback
        else False
        if fallback and all(value is False for value in fallback)
        else None,
        "turns": turns,
    }


def aggregate(rows):
    counts = Counter(row["status"] for row in rows)
    evaluated = counts["passed"] + counts["failed"]

    def scores(field):
        return [row[field] for row in rows if row[field] is not None]

    trajectory, response = (scores(field) for field in METRICS)
    return {
        "planned_cases": len(rows),
        "actually_evaluated": evaluated,
        "passed_cases": counts["passed"],
        "failed_cases": counts["failed"],
        "execution_errors": counts["execution_error"],
        "not_evaluated_cases": counts["not_evaluated"],
        "pass_rate": counts["passed"] / evaluated if evaluated else None,
        "average_trajectory_score": mean(trajectory) if trajectory else None,
        "average_response_match_score": mean(response) if response else None,
        "trajectory_scores_available": len(trajectory),
        "response_match_scores_available": len(response),
    }


def consolidate(sources):
    rows = []
    for category, path in sources.items():
        name = f"{category}_dev"
        planned = read_json(EVALUATION / "datasets" / f"{name}.evalset.json")[
            "eval_cases"
        ]
        raw = read_json(path)
        if raw["eval_set_id"] != name:
            raise ValueError(f"{path} is not a {name} result.")
        results = {}
        for case in raw["eval_case_results"]:
            if case["eval_id"] in results:
                raise ValueError(
                    f"Multiple native results for {case['eval_id']}. Select one run."
                )
            trajectory = next(
                (
                    metric
                    for metric in case.get("overall_eval_metric_results") or []
                    if metric["metric_name"] == METRICS["trajectory_score"]
                ),
                {},
            )
            criterion = trajectory.get("criterion") or {}
            if criterion.get("match_type") not in ("ANY_ORDER", 2) and trajectory:
                raise ValueError(
                    f"{path} has a different trajectory criterion than the baseline."
                )
            results[case["eval_id"]] = case
        if results.keys() - {case["eval_id"] for case in planned}:
            raise ValueError(f"{path} has unexpected case IDs.")
        rows.extend(
            case_result(category, case, results.get(case["eval_id"]))
            for case in planned
        )
    return rows


def write_outputs(output, sources, rows):
    output.mkdir(parents=True, exist_ok=True)
    summary = {
        "native_results": {
            category: path.as_posix() for category, path in sources.items()
        },
        **aggregate(rows),
        "categories": {
            category: aggregate([row for row in rows if row["category"] == category])
            for category in sources
        },
        "cases": rows,
    }
    (output / "summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    fields = [key for key in rows[0] if key != "turns"]
    turn_fields = list(rows[0]["turns"][0])
    with (output / "case_results.csv").open(
        "w", newline="", encoding="utf-8-sig"
    ) as file:
        writer = csv.DictWriter(
            file, fieldnames=[*fields, *(f"turn_{key}" for key in turn_fields)]
        )
        writer.writeheader()
        for row in rows:
            writer.writerow(
                {
                    **{field: row[field] for field in fields},
                    **{
                        f"turn_{key}": json.dumps(
                            [turn[key] for turn in row["turns"]], ensure_ascii=False
                        )
                        for key in turn_fields
                    },
                }
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--static-results", type=Path, required=True)
    parser.add_argument("--behavioural-results", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    sources = {"static": args.static_results, "behavioural": args.behavioural_results}
    write_outputs(args.output_dir, sources, consolidate(sources))


if __name__ == "__main__":
    main()
