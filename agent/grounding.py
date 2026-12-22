"""Validate structured claims against trusted ADK session evidence."""

import json
import math
import re
from collections import Counter
from datetime import UTC, datetime

_METRICS = {
    "transaction_count": ("transaction_count", "count", "Transactions"),
    "failed_count": ("failed_count", "count", "Failed transactions"),
    "successful_count": ("successful_count", "count", "Successful transactions"),
    "failure_rate": ("failure_rate", "fraction", "Failure rate"),
    "baseline_failure_rate": (
        "baseline_failure_rate",
        "fraction",
        "Baseline failure rate",
    ),
    "failure_rate_ratio": ("failure_rate_ratio", "ratio", "Failure rate vs. baseline"),
    "avg_latency_ms": ("weighted_avg_latency_ms", "ms", "Average latency"),
    "baseline_avg_latency_ms": (
        "baseline_avg_latency_ms",
        "ms",
        "Baseline average latency",
    ),
    "latency_ratio": ("latency_ratio", "ratio", "Latency vs. baseline"),
    "incident_risk_score": ("risk_score", "score", "Experimental incident risk score"),
}
_SCOPE = (
    "region",
    "channel",
    "as_of",
    "window_start",
    "window_end",
    "observation_timestamp",
)
_REQUEST_SCOPE = (*_SCOPE, "dataset", "invocation_id")
_REQUIRED_FACT_SCOPE = frozenset({"region", "channel", "observation_timestamp"})
_DEFAULT_FALLBACK_METRICS = {
    "failure_rate",
    "baseline_failure_rate",
    "incident_risk_score",
}


class GroundingError(ValueError):
    """A validation failure with a stable diagnostic code."""

    def __init__(self, code: str, reason: str):
        super().__init__(reason)
        self.code = code


def _unique_keys(pairs: list[tuple]) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON keys")
    return result


def parse_response(response: str | dict, *, envelope_only: bool = False) -> dict:
    """Parse JSON or a dictionary with claims, actions, and optional separate prose."""
    try:
        if isinstance(response, str):
            text = response.strip()
            # A single JSON fence is transport formatting. Surrounding prose,
            # extra blocks, and malformed JSON still fail the contract.
            fenced = re.fullmatch(
                r"```(?:json)?[ \t]*\r?\n(.*?)\r?\n```", text, re.DOTALL | re.IGNORECASE
            )
            parsed = json.loads(
                fenced[1] if fenced else text, object_pairs_hook=_unique_keys
            )
        else:
            parsed = response
    except json.JSONDecodeError as exc:
        raise GroundingError(
            "malformed_response",
            f"JSON parsing failed at line {exc.lineno}, column {exc.colno}. {exc.msg}.",
        ) from exc
    except (ValueError, RecursionError) as exc:
        raise GroundingError(
            "malformed_response", "Expected a structured JSON object."
        ) from exc
    if envelope_only and isinstance(parsed, dict) and parsed:
        return parsed
    if (
        not isinstance(parsed, dict)
        or not parsed
        or parsed.keys()
        - {
            "claims",
            "actions",
            "summary",
            "recommendation",
            "policy_assessment",
            "limitations",
        }
    ):
        raise GroundingError(
            "malformed_response", "Unexpected response fields or shape."
        )
    if any(not isinstance(parsed.get(key, []), list) for key in ("claims", "actions")):
        raise GroundingError("malformed_response", "Claims and actions must be lists.")
    if any(
        key in parsed and not isinstance(parsed[key], str)
        for key in ("summary", "recommendation", "limitations")
    ):
        raise GroundingError(
            "malformed_response",
            "Summary, recommendation, and limitations must be text.",
        )
    return parsed


def _timestamp(value: object) -> datetime:
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.utcoffset() is not None:
            return parsed.astimezone(UTC)
    except (TypeError, ValueError, OverflowError):
        pass
    raise GroundingError(
        "invalid_timestamp", "Use a timezone-aware ISO 8601 timestamp."
    )


def _check_scope(requested: dict, actual: dict) -> None:
    for key, value in requested.items():
        candidate = actual.get(key)
        if key in {"region", "channel", "dataset", "invocation_id"}:
            matches = isinstance(value, str) and bool(value) and value == candidate
        else:
            expected = _timestamp(value)
            matches = candidate is not None and expected == _timestamp(candidate)
        if not matches:
            raise GroundingError("scope_mismatch", f"Evidence does not match {key}.")


def _actual_scope(record: dict) -> dict:
    scope = record["scope"]
    return {
        **scope,
        "observation_timestamp": scope.get("prediction_timestamp")
        or scope.get("observation_end"),
        "dataset": record["source"].get("dataset"),
        "invocation_id": record.get("invocation_id"),
    }


def _check_request(actual_scope: dict, requested_scope: dict) -> None:
    if requested_scope.keys() - set(_REQUEST_SCOPE):
        raise GroundingError(
            "invalid_request_scope", "Unsupported request scope field."
        )
    _check_scope(requested_scope, actual_scope)


def _number(value: object, unit: str) -> bool:
    if type(value) is int:
        return (
            value >= 0
            and (unit not in {"fraction", "score"} or value <= 1)
            and (unit == "count" or value.bit_length() <= 1023)
        )
    return (
        unit != "count"
        and type(value) is float
        and math.isfinite(value)
        and value >= 0
        and (unit not in {"fraction", "score"} or value <= 1)
    )


def _measurement(
    record: dict, claim: dict, scope: dict, field: str
) -> tuple[dict, str]:
    """Select the aggregate by default or an explicitly identified 15-minute window."""
    facts = record["facts"]
    if not {"window_start", "window_end"} & claim.keys():
        return facts, field
    if not {"window_start", "window_end"} <= claim.keys():
        raise GroundingError("ambiguous_window", "Specify both window boundaries.")
    requested = tuple(_timestamp(claim[key]) for key in ("window_start", "window_end"))
    if all(
        scope.get(key) is not None for key in ("window_start", "window_end")
    ) and requested == (
        _timestamp(scope["window_start"]),
        _timestamp(scope["window_end"]),
    ):
        return facts, field
    matching = [
        row
        for row in facts.get("observations", [])
        if requested == (_timestamp(row["window_start"]), _timestamp(row["window_end"]))
    ]
    if len(matching) != 1:
        raise GroundingError(
            "ambiguous_window" if matching else "scope_mismatch",
            "Expected one matching observation window.",
        )
    scope.update(
        window_start=matching[0]["window_start"],
        window_end=matching[0]["window_end"],
        observation_timestamp=matching[0]["window_end"],
    )
    return matching[
        0
    ], "avg_latency_ms" if field == "weighted_avg_latency_ms" else field


def _validate_fact(claim: dict, evidence: dict) -> dict:
    metric = claim.get("metric")
    if not isinstance(metric, str) or metric not in _METRICS:
        raise GroundingError("unsupported_metric", "Metric is unsupported.")
    field, unit, label = _METRICS[metric]
    if claim.get("unit") != unit:
        raise GroundingError("incorrect_unit", f"Expected unit {unit}.")
    risk = metric == "incident_risk_score"
    expected_type, expected_tool = (
        ("predictive_assessment", "predict_incident_risk")
        if risk
        else ("observed_metrics", "query_ops_data")
    )
    if (evidence["evidence_type"], evidence["tool"]) != (expected_type, expected_tool):
        raise GroundingError(
            "wrong_evidence_type", "Evidence cannot support this metric."
        )
    if evidence["status"] != "ok":
        raise GroundingError(
            "unsuccessful_evidence", "Evidence result is unsuccessful."
        )
    scope = _actual_scope(evidence)
    facts, field = _measurement(evidence, claim, scope, field)
    _check_scope({key: claim[key] for key in _SCOPE if key in claim}, scope)
    actual, given = facts.get(field), claim.get("value")
    if metric == "successful_count":
        total, failed = facts.get("transaction_count"), facts.get("failed_count")
        if not (
            _number(total, "count") and _number(failed, "count") and failed <= total
        ):
            raise GroundingError(
                "missing_metric",
                "Expected valid total and failed counts for this observation.",
            )
        actual = total - failed
        if "value" not in claim:
            given = actual
    if not _number(actual, unit):
        raise GroundingError("missing_metric", "Evidence lacks a valid metric value.")
    if not _number(given, unit):
        raise GroundingError(
            "invalid_value", "Claim value must be finite and valid for its unit."
        )
    matches = (
        actual == given
        if unit == "count"
        else math.isclose(actual, given, rel_tol=1e-8, abs_tol=1e-10)
    )
    if not matches:
        raise GroundingError("value_mismatch", "Claim value differs from the evidence.")
    validated = {
        "evidence_id": evidence["evidence_id"],
        "metric": metric,
        "unit": unit,
        "label": label,
        "value": actual,
        "scope": scope,
    }
    if risk:
        validated.update(
            model_version=evidence["source"].get("served_model_version_id"),
            model_limitation=evidence["facts"].get("model_limitation"),
        )
    return validated


def validate_action(claim: dict, evidence: dict) -> dict:
    """Check that the exact incident and outcome were verified by the tool."""
    if (
        evidence.get("tool") != "create_incident"
        or evidence.get("evidence_type") != "action_result"
        or evidence.get("outcome") != "success"
        or evidence.get("status") not in ("created", "already_exists")
    ):
        raise GroundingError(
            "unverified_action", "Evidence does not confirm an incident result."
        )
    incident_id = evidence["facts"].get("incident_id")
    if (
        not isinstance(incident_id, str)
        or not incident_id
        or (
            claim.get("incident_id") != incident_id
            or claim.get("status") != evidence["status"]
            or claim.get("evidence_id") != evidence["evidence_id"]
        )
    ):
        raise GroundingError(
            "action_mismatch",
            "Incident identifier or status differs from the evidence.",
        )
    scope = _actual_scope(evidence)
    _check_scope({key: claim[key] for key in _SCOPE if key in claim}, scope)
    return {
        "incident_id": incident_id,
        "status": evidence["status"],
        "evidence_id": evidence["evidence_id"],
        "scope": scope,
    }


def validate_response(
    response: str | dict,
    registry: list[dict],
    *,
    requested_scope: dict | None = None,
    require_fact_scope: bool = False,
    observation_window: dict | None = None,
) -> dict:
    """Validate claims against registry records and optional caller-supplied scope.

    Pass a trusted as_of, observation timestamp, window, or invocation_id for current
    requests. Omitted claim scope is resolved only by a unique evidence ID.
    """
    errors, facts, actions = [], [], []
    checked = 0
    try:
        parsed = parse_response(response)
    except GroundingError as exc:
        errors.append({"code": exc.code, "reason": str(exc)})
    else:
        ids = Counter(record["evidence_id"] for record in registry)
        records = {record["evidence_id"]: record for record in registry}
        for key, validator, supported in (
            ("claims", _validate_fact, facts),
            ("actions", validate_action, actions),
        ):
            for index, claim in enumerate(parsed.get(key, [])):
                checked += 1
                try:
                    evidence_id = (
                        claim.get("evidence_id") if isinstance(claim, dict) else None
                    )
                    if not isinstance(evidence_id, str) or not ids[evidence_id]:
                        raise GroundingError(
                            "invalid_evidence_id", "No matching evidence ID."
                        )
                    if ids[evidence_id] != 1:
                        raise GroundingError(
                            "ambiguous_evidence",
                            "Evidence ID identifies multiple records.",
                        )
                    record = records[evidence_id]
                    if key == "claims" and record["outcome"] != "success":
                        raise GroundingError(
                            "unsuccessful_evidence", "Evidence result is unsuccessful."
                        )
                    if (
                        key == "claims"
                        and require_fact_scope
                        and not _REQUIRED_FACT_SCOPE <= claim.keys()
                    ):
                        raise GroundingError(
                            "missing_claim_scope",
                            "Numerical claims require an explicit segment and observation time.",
                        )
                    allowed = {"evidence_id", *_SCOPE}
                    allowed.update(
                        ("metric", "value", "unit")
                        if key == "claims"
                        else ("incident_id", "status")
                    )
                    if claim.keys() - allowed:
                        raise GroundingError(
                            "unsupported_claim_fields",
                            "Claim contains unsupported fields.",
                        )
                    validated = validator(claim, record)
                    if key == "claims" and observation_window:
                        _check_request(validated["scope"], observation_window)
                    _check_request(validated["scope"], requested_scope or {})
                    supported.append(validated)
                except GroundingError as exc:
                    errors.append(
                        {
                            "group": key,
                            "index": index,
                            "code": exc.code,
                            "reason": str(exc),
                        }
                    )
    valid = len(facts) + len(actions)
    return {
        "status": "invalid"
        if errors
        else "valid"
        if checked
        else "no_applicable_claims",
        "checked_count": checked,
        "valid_count": valid,
        "invalid_count": checked - valid,
        "errors": errors,
        "facts": facts,
        "actions": actions,
    }


def _render_time(timestamp: str) -> str:
    """Display normalized UTC boundaries at the precision supplied by the source."""
    value = _timestamp(timestamp)
    precision = (
        "microseconds"
        if value.microsecond
        else "seconds"
        if value.second
        else "minutes"
    )
    return value.isoformat(sep=" ", timespec=precision).replace("+00:00", " UTC")


def _render_scope(scope: dict) -> list[str]:
    segment = [
        scope[key].replace("_", " ").title()
        for key in ("region", "channel")
        if scope.get(key)
    ]
    lines = [f"**{' · '.join(segment)}**"] if segment else []
    if scope.get("horizon_start") and scope.get("horizon_end"):
        start, end = scope["horizon_start"], scope["horizon_end"]
        lines.append(
            f"Prediction horizon from the feature observation time {_render_time(start)} to {_render_time(end)}"
        )
        if (as_of := scope.get("as_of")) and _timestamp(as_of) != _timestamp(start):
            lines.append(
                f"Requested as of {_render_time(as_of)}. "
                "The forecast does not cover the full 30 minutes after that time."
            )
    elif scope.get("window_start") and scope.get("window_end"):
        start, end = scope["window_start"], scope["window_end"]
        lines.append(f"Observation window {_render_time(start)} to {_render_time(end)}")
    elif timestamp := scope.get("observation_timestamp") or scope.get("as_of"):
        lines.append(f"As of {_render_time(timestamp)}")
    return lines


def _render_value(value: float, unit: str) -> str:
    match unit:
        case "fraction":
            return f"{value * 100:.2f}%"
        case "count":
            return f"{value:,d}"
        case "ms":
            return f"{value:,.1f} ms"
        case "ratio":
            return f"{value:.2f}×"
        case "score":
            rounded = f"{value:.4f}"
            if rounded == "0.5000" and value != 0.5:
                # Preserve the threshold side when four decimals would hide it.
                rounded = f"{'<' if value < 0.5 else '>'}{rounded}"
            return f"{rounded} on a 0–1 scale"
        case _:
            raise ValueError(f"Unknown metric unit {unit}")


def render_supported_claims(validation: dict) -> str:
    """Render validated facts and actions without copying model prose."""
    groups = {}
    for fact in validation["facts"]:
        scope = fact["scope"]
        key = (
            fact["evidence_id"],
            scope.get("window_start"),
            scope.get("window_end"),
        )
        groups.setdefault(key, {})[fact["metric"]] = fact

    sections = {
        "Observed evidence": [],
        "Predictive assessment": [],
        "Incident outcome": [],
    }
    for (evidence_id, _, _), metrics in groups.items():
        first = next(iter(metrics.values()))
        scope = first["scope"]
        metadata = _render_scope(scope)
        source = scope.get("dataset")
        metadata.append(
            f"Evidence [{evidence_id}]" + (f" · `{source}`" if source else "")
        )
        bullets = "\n".join(
            f"- **{fact['label']}** {_render_value(fact['value'], fact['unit'])}"
            for fact in metrics.values()
        )
        blocks = ["\n\n".join(metadata), bullets]
        if first["unit"] == "score":
            blocks.append(
                "Higher scores indicate greater model-assessed incident risk over the forecast horizon."
            )
            if version := first["model_version"]:
                blocks.append(f"Served model version `{version}`.")
            blocks.append(
                first["model_limitation"]
                or "Experimental model trained on synthetic data. The score is not a calibrated probability."
            )
        section = (
            "Predictive assessment" if first["unit"] == "score" else "Observed evidence"
        )
        sections[section].append("\n\n".join(blocks))
    for action in validation["actions"]:
        outcome = (
            "Incident created"
            if action["status"] == "created"
            else "Incident already exists. No duplicate was created"
        )
        sections["Incident outcome"].append(
            "\n\n".join(
                [
                    f"**{outcome} ({action['incident_id']})** [{action['evidence_id']}]",
                    *_render_scope(action["scope"]),
                ]
            )
        )
    return "\n\n".join(
        "\n\n".join([f"### {heading}", *groups])
        for heading, groups in sections.items()
        if groups
    )


def fallback_response(
    registry: list[dict], *, requested_scope: dict, metrics: set[str] | None = None
) -> str:
    """Render only verified evidence matched to a trusted request time or invocation."""
    notice = "> **Validation note:** Some claims could not be verified. Here is what the available evidence supports."
    if not requested_scope.keys() & {
        "as_of",
        "observation_timestamp",
        "window_end",
        "invocation_id",
    }:
        return notice + "\n\nNo time-matched evidence was selected."
    facts, actions = [], []
    selected_metrics = (
        (_METRICS.keys() & metrics or _DEFAULT_FALLBACK_METRICS)
        if metrics is not None
        else _METRICS.keys()
    )
    for record in registry:
        evidence_id = record["evidence_id"]
        if record["evidence_type"] == "action_result":
            # A matching invocation ties the action to the request even when its
            # result has no analytical dataset or window boundaries.
            scope = dict(requested_scope)
            if scope.get("invocation_id") and scope["invocation_id"] == record.get(
                "invocation_id"
            ):
                for key in (
                    "dataset",
                    "window_start",
                    "window_end",
                    "observation_timestamp",
                ):
                    scope.pop(key, None)
            action = {
                "evidence_id": evidence_id,
                "incident_id": record["facts"].get("incident_id"),
                "status": record["status"],
            }
            actions.extend(
                validate_response(
                    {"actions": [action]}, registry, requested_scope=scope
                )["actions"]
            )
            continue
        claims = [
            {
                "evidence_id": evidence_id,
                "metric": metric,
                "value": record["facts"][field],
                "unit": unit,
            }
            for metric, (field, unit, _) in _METRICS.items()
            if field in record["facts"] and metric in selected_metrics
        ]
        if (
            "successful_count" in selected_metrics
            and record["tool"] == "query_ops_data"
        ):
            claims.append(
                {
                    "evidence_id": evidence_id,
                    "metric": "successful_count",
                    "unit": "count",
                }
            )
        facts.extend(
            validate_response(
                {"claims": claims}, registry, requested_scope=requested_scope
            )["facts"]
        )
    rendered = render_supported_claims({"facts": facts, "actions": actions})
    return (
        f"{notice}\n\n{rendered}"
        if rendered
        else notice + "\n\nNo verified evidence matched the request."
    )
