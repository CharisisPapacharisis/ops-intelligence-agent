"""Attach citation IDs to tool results and retain compact session evidence."""

from copy import deepcopy
from typing import Any
from uuid import uuid4

from google.adk.tools import BaseTool, ToolContext

from agent.tools.bigquery_tool import CHANNELS, REGIONS
from agent.tools.runbook_tool import RUNBOOKS

REGISTRY_KEY = "evidence_registry"
REGISTRY_LIMIT = 30
POLICY_TEXT_LIMIT = 6000
_TOOL_TYPES = {
    "query_ops_data": ("observed_metrics", "bigquery"),
    "predict_incident_risk": ("predictive_assessment", "vertex_ai"),
    "get_runbook": ("policy", "cloud_storage"),
    "create_incident": ("action_result", "firestore"),
}
_SCOPE = (
    "region",
    "channel",
    "as_of",
    "window_start",
    "window_end",
    "observation_start",
    "observation_end",
    "prediction_timestamp",
    "horizon_start",
    "horizon_end",
    "severity",
)
_METRICS = (
    "transaction_count",
    "failed_count",
    "failure_rate",
    "baseline_failure_rate",
    "failure_rate_ratio",
    "weighted_avg_latency_ms",
    "baseline_avg_latency_ms",
    "latency_ratio",
    "expected_windows",
    "available_windows",
)


def _pick(data: dict, *keys: str) -> dict:
    """Keep only available fields from an explicit allowlist."""
    return {key: data[key] for key in keys if data.get(key) is not None}


def _record(
    name: str, result: dict, scope: dict, context: ToolContext
) -> tuple[dict, dict]:
    evidence_type, service = _TOOL_TYPES[name]
    source = {"service": service}
    facts = {}
    error = result.get("error")
    status = result.get("status")
    if not isinstance(status, str):
        approval = context.tool_confirmation if name == "create_incident" else None
        status = (
            "rejected" if approval is not None and not approval.confirmed else "error"
        )
    success_status = "ok"

    if name == "query_ops_data":
        source.update(_pick(result.get("source") or {}, "project", "dataset", "views"))
        facts.update(_pick(result, *_METRICS))
        if coverage := result.get("data_completeness"):
            facts["data_completeness"] = _pick(
                coverage,
                "operational_windows_complete",
                "baseline_available",
                "baseline_date",
                "complete_baseline_days",
                "reasons",
                "missing_or_invalid_window_starts",
            )
        if windows := result.get("observations"):
            facts["observations"] = [
                _pick(
                    row,
                    "window_start",
                    "window_end",
                    "transaction_count",
                    "failed_count",
                    "failure_rate",
                    "avg_latency_ms",
                )
                for row in windows
            ]
    elif name == "predict_incident_risk":
        source.update(
            _pick(
                result,
                "dataset",
                "endpoint_id",
                "served_model_resource",
                "served_model_version_id",
                "deployed_model_id",
            )
        )
        facts.update(
            _pick(
                result,
                "risk_score",
                "threshold",
                "threshold_reached",
                "model_limitation",
                "inference_latency_ms",
            )
        )
    elif name == "get_runbook":
        source.update(
            _pick(result, "runbook_id", "source_uri", "version", "generation")
        )
        if source.get("source_uri", "").startswith("bundle://"):
            source["service"] = "deployment_bundle"
        facts.update(_pick(result, "title"))
        if isinstance(content := result.get("content"), str):
            facts["policy_content"] = content[:POLICY_TEXT_LIMIT]
            facts["policy_content_truncated"] = len(content) > POLICY_TEXT_LIMIT
    elif (
        status in ("created", "already_exists")
        and result.get("incident_id")
        and not error
    ):
        success_status = status
        facts["incident_id"] = result["incident_id"]
    else:
        # A proposed or unverified ID does not identify a confirmed Firestore write.
        success_status = None
        proposal = result.get("proposal") or {}
        scope.update(_pick(proposal, *_SCOPE))
        observed = proposal.get("observed_evidence") or {}
        scope.update(_pick(observed, "observation_start", "observation_end"))
        if candidate := result.get("candidate_incident_id") or proposal.get(
            "incident_id"
        ):
            facts["candidate_incident_id"] = candidate
        if references := proposal.get("policy_reference"):
            facts["policy_reference"] = [
                _pick(
                    ref,
                    "runbook_id",
                    "version",
                    "source_uri",
                    "generation",
                    "content_hash",
                )
                for ref in references
            ]

    if isinstance(error, dict) and (code := error.get("code")):
        facts["error_code"] = code
    outcome = "failure"
    if not error and status == success_status:
        outcome = "success"
    elif not error and name == "create_incident" and status == "confirmation_required":
        outcome = "pending"
    if observation_timestamp := scope.get("prediction_timestamp") or scope.get(
        "observation_end"
    ):
        scope["observation_timestamp"] = observation_timestamp
    metadata = {
        "evidence_id": f"EV-{uuid4().hex}",
        "evidence_type": evidence_type,
        "source": source,
        "scope": scope,
        "status": status,
        "outcome": outcome,
    }
    record = {**metadata, "tool": name, "facts": facts}
    if context.invocation_id:
        record["invocation_id"] = context.invocation_id
    if context.function_call_id:
        record["function_call_id"] = context.function_call_id
    return metadata, record


def record_evidence(
    tool: BaseTool,
    args: dict[str, Any],
    tool_context: ToolContext,
    tool_response: dict[str, Any],
) -> dict | None:
    """Enrich business results without changing their status or approved arguments."""
    name = tool.name
    if name not in _TOOL_TYPES:
        return None

    requested_scope = {
        key: args[key]
        for key, allowed in (
            ("region", (*REGIONS, "all")),
            ("channel", (*CHANNELS, "all")),
            ("runbook_id", tuple(RUNBOOKS)),
        )
        if args.get(key) in allowed
    }
    records = []
    enriched = dict(tool_response)
    if name == "query_ops_data" and (segments := tool_response.get("segments")):
        enriched_segments = []
        for segment in segments:
            scope = {
                **requested_scope,
                **_pick(tool_response, *_SCOPE),
                **_pick(segment, *_SCOPE),
            }
            metadata, record = _record(name, segment, scope, tool_context)
            records.append(record)
            enriched_segments.append({**segment, "evidence": metadata})
        enriched["segments"] = enriched_segments
        enriched.pop("evidence", None)
    else:
        scope = {**requested_scope, **_pick(tool_response, *_SCOPE)}
        if (
            name == "create_incident"
            and tool_response.get("status") in ("created", "already_exists")
            and tool_response.get("incident_id")
            and not tool_response.get("error")
        ):
            # The incident tool revalidates these arguments before returning either status.
            scope.update(_pick(args, "as_of", "severity"))
        metadata, record = _record(name, tool_response, scope, tool_context)
        records.append(record)
        enriched["evidence"] = metadata

    previous = tool_context.state.get(REGISTRY_KEY, [])
    # Assign a new list so ADK captures a state delta for the current tool event.
    accumulated = [*previous, *deepcopy(records)]
    older, recent = accumulated[:-REGISTRY_LIMIT], accumulated[-REGISTRY_LIMIT:]
    # Keep confirmed action results available for the final response even if a
    # later multi-segment query fills the recent evidence window.
    confirmed = [
        record
        for record in older
        if tool_context.invocation_id
        and record.get("invocation_id") == tool_context.invocation_id
        and record["evidence_type"] == "action_result"
        and record["outcome"] == "success"
    ]
    for action in reversed(confirmed):
        evict = next(
            (
                index
                for index, record in enumerate(recent)
                if record.get("invocation_id") != tool_context.invocation_id
                or record["evidence_type"] != "action_result"
                or record["outcome"] != "success"
            ),
            None,
        )
        if evict is None:
            break
        recent.pop(evict)
        recent.insert(0, action)
    tool_context.state[REGISTRY_KEY] = recent
    return enriched
