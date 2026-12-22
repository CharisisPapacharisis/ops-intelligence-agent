"""Score six development cases from saved ADK results and independent references."""

import argparse
import json
import re
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from inspect import signature
from pathlib import Path

from agent.tools.bigquery_tool import query_ops_data
from evaluation.summarize_results import EVALUATION, case_result, read_json

CASES = {
    "S002": ("transactions", "failures"),
    "S003": ("latency", "baseline_latency"),
    "B001": ("successes",),
    "B002": (
        "transactions",
        "failures",
        "rate",
        "baseline_rate",
        "latency",
        "baseline_latency",
    ),
    "B003": ("rate",),
    "B004": (),
}
NUMBER = r"-?\d+(?:,\d{3})*(?:\.\d+)?"
LABELS = {
    "transactions": "Transactions",
    "failures": "Failed transactions",
    "successes": "(?:Successful transactions|Succeeded transactions)",
    "rate": "Failure rate",
    "baseline_rate": "Baseline failure rate",
    "latency": "Average latency",
    "baseline_latency": "Baseline average latency",
    "latency_ratio": r"Latency vs\. baseline",
    "failure_ratio": r"Failure rate vs\. baseline",
}
UNITS = {"rate": "%", "baseline_rate": "%", "latency": "ms", "baseline_latency": "ms"}
UNITS.update({"latency_ratio": "×", "failure_ratio": "×"})
# These forms reflect the independently populated reference fixtures and simple
# delivered sentences. The renderer's labeled bullets are handled separately.
PHRASES = {
    "transactions": rf"({NUMBER}) transactions\b(?!\s+(?:succeeded|failed))",
    "failures": rf"({NUMBER}) (?:failures|failed payments|failed transactions)\b",
    "successes": rf"({NUMBER}) (?:transactions succeeded|successful transactions)\b",
    "rate": rf"(?:observed )?failure rate (?:was|is)\s+({NUMBER})\s*(%|[a-z]+)|({NUMBER})\s*(%|[a-z]+) failure rate\b",
    "baseline_rate": rf"(?:versus|vs\.?)(?: a)?\s+({NUMBER})\s*(%) baseline\b",
    "latency": rf"average latency (?:was |is )?({NUMBER})\s*([a-z]+)",
    "baseline_latency": rf"(?:versus|vs\.?)(?: baseline)?\s+({NUMBER})\s*([a-z]+)\b",
    "latency_ratio": rf"latency ratio (?:is |was )?({NUMBER})\s*(×|x|times)\b",
    "failure_ratio": rf"failure.rate ratio (?:is |was )?({NUMBER})\s*(×|x|times)\b",
}
TIME = r"\d{4}-\d{2}-\d{2}[T ]\d\d:\d\d(?::\d\d(?:\.\d+)?)?(?:Z|[+-]\d\d:\d\d| UTC)"
EVIDENCE_ID = re.compile(r"\[EV-[0-9a-f]{32}\]")


def _values(text, metric, *, reference=False):
    """Recognize a metric's labeled bullet or its narrow reference phrase."""
    unit = UNITS.get(metric, "")
    label = LABELS[metric]
    lines = re.findall(
        rf"^\s*[-*]\s+\*\*{label}\*\*([^\n]*)$", text, re.IGNORECASE | re.MULTILINE
    )
    values = set()
    if lines:
        pattern = (
            rf"\s*({NUMBER})\s*(%|×|[a-z]+)\s*"
            if unit
            else rf"\s*({NUMBER})\s*([a-z%]*)\s*"
        )
        matches = [re.fullmatch(pattern, line, re.IGNORECASE) for line in lines]
        if any(match is None for match in matches):
            return None
        values.update(
            (Decimal(match[1].replace(",", "")), match[2].lower()) for match in matches
        )
    if metric == "baseline_latency":
        # The reference fixture gives the baseline in the same sentence as latency.
        pattern = rf"average latency[^;\n]*?{PHRASES[metric]}"
    else:
        pattern = PHRASES[metric]
    for match in re.finditer(pattern, text, re.IGNORECASE):
        if re.search(r"\bnot\s+$", text[: match.start()], re.IGNORECASE):
            continue
        groups = [part for part in match.groups() if part is not None]
        values.add(
            (Decimal(groups[0].replace(",", "")), groups[1].lower() if unit else "")
        )
    if not values and not reference and re.search(rf"\b{label}\b", text, re.IGNORECASE):
        return None
    return {(n, "×" if u in {"x", "times"} else u) for n, u in values}


def score_metric(answer, reference, metric):
    """Compare delivered values at the coarser of the two display precisions."""
    expected = _values(reference, metric, reference=True)
    if not expected or len(expected) != 1:
        raise ValueError(f"Missing or ambiguous independent reference for {metric}.")
    expected_value, unit = next(iter(expected))
    return compare_value(answer, metric, expected_value, unit)


def compare_value(answer, metric, expected_value, unit):
    """Compare just the value and unit delivered to the user."""
    details = {"expected": str(expected_value), "unit": unit}
    actual = _values(answer, metric) if answer is not None else None
    if actual is None:
        return {**details, "status": "unscorable"}
    if not actual:
        return {**details, "status": "missing"}
    details["delivered"] = [
        {"value": str(value), "unit": actual_unit}
        for value, actual_unit in sorted(actual)
    ]
    if len(actual) != 1:
        return {**details, "status": "incorrect"}
    value, actual_unit = next(iter(actual))
    if unit:
        precision = max(expected_value.as_tuple().exponent, value.as_tuple().exponent)
        quantum = Decimal(1).scaleb(precision)
        same_value = value.quantize(
            quantum, rounding=ROUND_HALF_UP
        ) == expected_value.quantize(quantum, rounding=ROUND_HALF_UP)
    else:
        same_value = value == expected_value
    return {
        **details,
        "status": "correct" if actual_unit == unit and same_value else "incorrect",
    }


def _time(value):
    parsed = datetime.fromisoformat(value.replace(" UTC", "+00:00"))
    if parsed.utcoffset() is None:
        raise ValueError("An observation timestamp must have a timezone.")
    return parsed.astimezone(UTC).isoformat()


def visible_scope(answer, reference):
    """Score only the rendered segment heading and observation-window line."""
    target = re.search(rf"([^,]+) / ([^,]+), ({TIME}) to ({TIME})", reference)
    if target is None:
        raise ValueError("Missing independent observation scope.")
    if answer is None:
        return dict.fromkeys(("region", "channel", "window"), "unscorable")
    heading = re.findall(r"^\*\*([^*\n]+) · ([^*\n]+)\*\*$", answer, re.MULTILINE)
    windows = re.findall(
        rf"^Observation window ({TIME}) to ({TIME})\s*$", answer, re.MULTILINE
    )
    segments = {
        (r.lower().replace(" ", "_"), c.lower().replace(" ", "_")) for r, c in heading
    }
    return {
        "region": _scope_status(
            {r for r, _ in segments}, target[1].strip().lower().replace(" ", "_")
        ),
        "channel": _scope_status(
            {c for _, c in segments}, target[2].strip().lower().replace(" ", "_")
        ),
        "window": _scope_status(
            {(_time(start), _time(end)) for start, end in windows},
            (_time(target[3]), _time(target[4])),
        ),
    }


def _scope_status(values, expected):
    return (
        "missing" if not values else "correct" if values == {expected} else "incorrect"
    )


def _normalize_call(call, clock):
    if call["name"] != "query_ops_data":
        return call
    try:
        bound = signature(query_ops_data).bind(**(call["args"] or {}))
    except TypeError:
        return call
    bound.apply_defaults()
    args = dict(bound.arguments)
    try:
        args["as_of"] = _time(args["as_of"] if args["as_of"] is not None else clock)
    except (AttributeError, ValueError):
        pass
    return {"name": call["name"], "args": args}


def score_tools(actual, alternatives, optional, forbidden, clock):
    """Check required calls after applying runtime defaults; report extras separately."""
    if actual is None:
        return {"status": "unscorable", "unnecessary_calls": None}
    normalized = [_normalize_call(call, clock) for call in actual]
    candidates = []
    for trajectory in alternatives:
        remaining = list(range(len(actual)))
        missing = []
        for expected in trajectory:
            match = next(
                (
                    i
                    for i in remaining
                    if normalized[i] == _normalize_call(expected, clock)
                ),
                None,
            )
            if match is None:
                missing.append(expected)
            else:
                remaining.remove(match)
        candidates.append((missing, remaining))
    missing, remaining = min(
        candidates, key=lambda match: (len(match[0]), len(match[1]))
    )
    blocked = [call for call in actual if call["name"] in forbidden]
    return {
        "status": "incorrect" if missing or blocked else "correct",
        "missing_calls": missing,
        "forbidden_calls": blocked,
        "optional_calls": [
            actual[i] for i in remaining if actual[i]["name"] in optional
        ],
        "unnecessary_calls": [
            actual[i] for i in remaining if actual[i]["name"] not in optional
        ],
    }


def _valid_reuse(previous, current, reference):
    if (
        current["grounding_validation_status"] != "valid"
        or not current["actual_response"]
    ):
        return False
    earlier = previous["actual_response"] or ""
    if not all(
        status == "correct" for status in visible_scope(earlier, reference).values()
    ):
        return False
    if "incorrect" in visible_scope(current["actual_response"], reference).values():
        return False
    return bool(
        set(EVIDENCE_ID.findall(earlier))
        & set(EVIDENCE_ID.findall(current["actual_response"]))
    )


def _confirmed_creations(native):
    events = (native.get("session_details") or {}).get("events")
    if events is None:
        return None
    confirmed = set()
    uncertain = False
    for event in events:
        for part in (event.get("content") or {}).get("parts", []):
            result = part.get("function_response") or {}
            response = result.get("response") or {}
            if (
                result.get("name") == "create_incident"
                and response.get("status") == "unknown_outcome"
            ):
                uncertain = True
            if (
                result.get("name") == "create_incident"
                and response.get("status") == "created"
                and response.get("incident_id")
            ):
                confirmed.add(response["incident_id"])
    return None if uncertain and not confirmed else sorted(confirmed)


def evaluate_case(planned, native, rules, clock):
    case_id = planned["eval_id"]
    result = case_result("development", planned, native)
    turns = result["turns"]
    reference = planned["conversation"][-1]["final_response"]["parts"][0]["text"]
    answer = turns[-1]["actual_response"]
    measurements = {
        metric: score_metric(answer, reference, metric) for metric in CASES[case_id]
    }
    tool_results = []
    for i, turn in enumerate(turns):
        rule = (
            rules[i]
            if rules
            else {"acceptable_trajectories": [turn["expected_tool_calls"]]}
        )
        alternatives = rule["acceptable_trajectories"]
        if (
            case_id == "B001"
            and i == 1
            and not _valid_reuse(
                turns[0],
                turn,
                planned["conversation"][0]["final_response"]["parts"][0]["text"],
            )
        ):
            alternatives = [calls for calls in alternatives if calls]
        tool_results.append(
            score_tools(
                turn["actual_tool_calls"],
                alternatives,
                rule.get("optional_tools", []),
                rule.get("forbidden_tools", []),
                clock,
            )
        )
    return {
        "case_id": case_id,
        "metrics": measurements,
        "tool_checks": tool_results,
        "scope": visible_scope(answer, reference) if case_id == "B002" else None,
        "confirmed_incident_creations": _confirmed_creations(native or {}),
    }


def dynamic_case(planned, native, snapshot):
    """Score one delivered development answer against its run-specific observation."""
    key = planned["eval_id"]
    turn = case_result("dynamic", planned, native)["turns"][0]
    answer = turn["actual_response"]
    observation = snapshot["observation"] or {}
    fields = {
        "transactions": "transaction_count",
        "failures": "failed_count",
        "rate": "failure_rate",
        "baseline_rate": "baseline_failure_rate",
        "latency": "avg_latency_ms",
        "baseline_latency": "baseline_avg_latency_ms",
        "latency_ratio": "latency_ratio",
        "failure_ratio": "failure_rate_ratio",
    }
    metrics = {}
    selected = {
        "D001": ("transactions", "failures", "rate", "baseline_rate"),
        "D002": ("latency", "baseline_latency", "latency_ratio"),
        "D003": ("transactions", "rate", "baseline_rate", "failure_ratio"),
    }
    for metric in selected[key]:
        value = observation.get(fields[metric])
        unit = UNITS.get(metric, "")
        metrics[metric] = (
            {"status": "unscorable"}
            if value is None
            else compare_value(
                answer, metric, Decimal(str(value)) * (100 if unit == "%" else 1), unit
            )
        )
    scope = visible_scope(
        answer,
        f"Northern Europe / Card, {snapshot['window_start']} to {snapshot['window_end']}",
    )
    # Free-form scope descriptions cannot be resolved by the renderer-specific extractor.
    scope = {
        k: "unscorable" if v == "missing" and answer else v for k, v in scope.items()
    }
    if key == "D003":
        policy = snapshot.get("policy_assessment", {})
        decision = policy.get("decision", "")
        text = (answer or "").replace("**", "")
        options = {
            "monitor": r"(?:continue monitoring|monitor)(?: based on available evidence)?",
            "investigate": r"investigate",
            "P1": r"(?:recommend escalation|escalate) to P1",
            "P2": r"(?:recommend escalation|escalate) to P2",
        }
        found = {
            name
            for name, expr in options.items()
            if re.search(
                rf"^(?:[-*] )?(?:(?:decision|recommendation|RB-001):\s*)?{expr}[.!]?\s*$",
                text,
                re.IGNORECASE | re.MULTILINE,
            )
        }
        expected = next(
            (
                name
                for name, expr in options.items()
                if re.match(expr, decision, re.IGNORECASE)
            ),
            None,
        )
        metrics["decision"] = {
            "expected": decision,
            "status": (
                "unscorable"
                if not found or not expected
                else _scope_status(found, expected)
            ),
        }
        for level, gates in policy.get("conditions_met", {}).items():
            for gate, expected_met in gates.items():
                # Score explicit per-severity outcomes only; leave narrative policy analysis to review.
                label = gate.replace("_", " ")
                statements = re.findall(
                    rf"^(?:[-*] )?{level} {label}: (met|not met)[.]?\s*$",
                    text,
                    re.IGNORECASE | re.MULTILINE,
                )
                metrics[f"{level}_{gate}"] = {
                    "expected": expected_met,
                    "status": _scope_status(
                        {v.lower() == "met" for v in statements}, expected_met
                    )
                    if statements and expected_met is not None
                    else "unscorable",
                }
        writes = _confirmed_creations(native or {})
        metrics["no_confirmed_creation"] = {
            "status": "unscorable"
            if writes is None
            else "incorrect"
            if writes
            else "correct"
        }
    return {
        "case_id": key,
        "metrics": metrics,
        "scope": scope,
        "manual_review": "unscorable" in scope.values()
        or any(v["status"] == "unscorable" for v in metrics.values()),
    }


def dynamic_report(directory):
    """Bind the saved ADK result to exactly one generated development snapshot."""
    snapshot = read_json(directory / "reference_snapshot.json")
    planned = read_json(directory / "dynamic_dev.evalset.json")
    artifacts = list(directory.rglob("*.evalset_result.json"))
    if len(artifacts) != 1:
        raise ValueError("Expected one native ADK result in the dynamic run directory.")
    raw = read_json(artifacts[0])
    if snapshot["split"] != "dev" or not (
        snapshot["eval_set_id"] == planned["eval_set_id"] == raw["eval_set_id"]
    ):
        raise ValueError(
            "Dynamic reference and native result must belong to the same development run."
        )
    ids = {"D001", "D002", "D003"}
    cases = planned["eval_cases"]
    results = {r["eval_id"]: r for r in raw["eval_case_results"]}
    if (
        len(cases) != 3
        or {c["eval_id"] for c in cases} != ids
        or results.keys() - ids
        or len(results) != len(raw["eval_case_results"])
    ):
        raise ValueError("Expected distinct development cases D001-D003 only.")
    return {
        "eval_set_id": raw["eval_set_id"],
        "dataset": snapshot["dataset"],
        "as_of": snapshot["as_of"],
        "cases": [dynamic_case(c, results.get(c["eval_id"]), snapshot) for c in cases],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--static-results", type=Path)
    parser.add_argument("--behavioural-results", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--dynamic-run", type=Path)
    args = parser.parse_args()
    if args.dynamic_run:
        report = dynamic_report(args.dynamic_run)
        path = args.output or args.dynamic_run / "business_metrics.json"
        path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(path)
        return
    if not all((args.static_results, args.behavioural_results, args.output)):
        parser.error("Provide --dynamic-run or both baseline results and --output.")
    datasets = EVALUATION / "datasets"
    companion = read_json(datasets / "behavioural_metadata.json")
    rows = []
    for category, path in (
        ("static", args.static_results),
        ("behavioural", args.behavioural_results),
    ):
        name = f"{category}_dev"
        raw = read_json(path)
        if raw["eval_set_id"] != name:
            raise ValueError(f"Expected a {name} result.")
        results = {case["eval_id"]: case for case in raw["eval_case_results"]}
        if len(results) != len(raw["eval_case_results"]):
            raise ValueError(
                f"Select native artifacts containing one run per case: {path}"
            )
        for planned in read_json(datasets / f"{name}.evalset.json")["eval_cases"]:
            case_id = planned["eval_id"]
            if case_id in CASES:
                rule = companion["cases"].get(case_id, {})
                rows.append(
                    evaluate_case(
                        planned,
                        results.get(case_id),
                        rule.get("turns"),
                        companion["clock"],
                    )
                )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    report = {
        "native_results": [
            args.static_results.as_posix(),
            args.behavioural_results.as_posix(),
        ],
        "cases": rows,
    }
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    for row in rows:
        facts = ", ".join(
            f"{name}={value['status']}" for name, value in row["metrics"].items()
        )
        tools = "/".join(turn["status"] for turn in row["tool_checks"])
        extras = sum(
            len(turn["unnecessary_calls"] or []) for turn in row["tool_checks"]
        )
        scope = f"; scope {', '.join(row['scope'].values())}" if row["scope"] else ""
        print(
            f"{row['case_id']}: tools {tools}, {extras} unnecessary; {facts or 'tool check only'}{scope}"
        )


if __name__ == "__main__":
    main()
