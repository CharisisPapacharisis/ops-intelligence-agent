"""Create a Firestore incident only after native ADK confirmation."""

import asyncio
import hashlib
import json
from datetime import timedelta
from itertools import pairwise
from math import isclose
from typing import Any

from dotenv import load_dotenv
from google.adk.tools import FunctionTool, ToolContext
from google.api_core.exceptions import (
    AlreadyExists,
    Forbidden,
    InvalidArgument,
    NotFound,
    Unauthorized,
)
from google.auth.exceptions import GoogleAuthError
from google.cloud import firestore

from agent.operational_config import evaluation_mode_enabled, read_only_enabled
from agent.tools.bigquery_tool import CHANNELS, REGIONS, query_ops_data
from agent.tools.runbook_tool import get_runbook
from ml.predict import CLOUD_ERRORS, required_env, utc_timestamp

# Digests of the normalized, version 1.0 policies enforced by this tool.
POLICY_HASHES = {
    "RB-001": "cb4e1da974a8ccf10e245218e96709fb2a11802c0ebeb2f44e6102e4156542dd",
    "RB-003": "c1eb896176d185fcf8168f8d271407171153aad34487ee71411d31450bb0f798",
}
PROPOSAL_FIELDS = {
    "region",
    "channel",
    "severity",
    "as_of",
    "summary",
    "recommended_action",
}


class ProposalError(ValueError):
    """A proposal cannot proceed to approval or creation."""

    def __init__(self, status: str, message: str):
        super().__init__(message)
        self.status = status


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
    ).hexdigest()


def _policy_references() -> list[dict]:
    references = []
    for runbook_id, expected_hash in POLICY_HASHES.items():
        runbook = get_runbook(runbook_id)
        if runbook["status"] != "ok":
            raise ProposalError("insufficient_data", f"{runbook_id} is unavailable.")
        content = "\n".join(runbook["content"].splitlines()).strip()
        content_hash = _digest(content)
        if content_hash != expected_hash or runbook["runbook_id"] != runbook_id:
            raise ProposalError(
                "not_eligible",
                f"{runbook_id} differs from the policy supported by this tool.",
            )
        references.append(
            {
                "runbook_id": runbook_id,
                "version": runbook["version"],
                "source_uri": runbook["source_uri"],
                "generation": runbook["generation"],
                "content_hash": content_hash,
            }
        )
    return references


def _at_least(value: float, minimum: float) -> bool:
    """Allow for floating-point roundoff at an inclusive policy boundary."""
    return value >= minimum or isclose(value, minimum, rel_tol=1e-12)


def escalation_conditions(segment: dict) -> dict:
    """Check RB-001's four gates; unavailable inputs leave a condition unknown."""
    rows = segment.get("observations") or []
    complete = (
        segment.get("expected_windows")
        == segment.get("available_windows")
        == len(rows)
        == 4
    )
    baseline = segment.get("baseline_failure_rate")
    count = segment.get("transaction_count")
    actual_rate = segment.get("failure_rate")
    ratio = segment.get("failure_rate_ratio")
    gates = {}
    for severity, volume, rate, multiple in (("P1", 100, 0.10, 3), ("P2", 50, 0.05, 2)):
        sustained = None
        if complete and baseline is not None and baseline > 0:
            floor = max(rate, multiple * baseline)
            pairs = [
                (left.get("failure_rate"), right.get("failure_rate"))
                for left, right in pairwise(rows)
                if left.get("window_end")
                and left["window_end"] == right.get("window_start")
            ]
            if any(
                all(v is not None and _at_least(v, floor) for v in pair)
                for pair in pairs
            ):
                sustained = True
            elif len(pairs) == 3 and all(None not in pair for pair in pairs):
                sustained = False
        gates[severity] = {
            "Hourly volume": count >= volume
            if complete and count is not None
            else None,
            "Hourly failure rate": actual_rate >= rate
            if complete and actual_rate is not None
            else None,
            "Multiple of baseline": _at_least(ratio, multiple)
            if complete and ratio is not None and baseline and baseline > 0
            else None,
            "Consecutive degraded windows": sustained,
        }
    return gates


def _eligible_severity(segment: dict) -> str | None:
    """Apply RB-001's P1 and P2 conditions to one complete hour."""
    rows = segment["observations"]
    baseline = segment["baseline_failure_rate"]
    if (
        segment["status"] != "ok"
        or segment["expected_windows"] != 4
        or segment["available_windows"] != 4
        or len(rows) != 4
        or not 0 < (baseline or 0) <= 1
        or segment["transaction_count"] < 50
    ):
        raise ProposalError(
            "insufficient_data",
            "Need four complete windows, sufficient volume, and a positive baseline failure rate.",
        )

    for severity, gates in escalation_conditions(segment).items():
        if all(gates.values()):
            return severity
    return None


def _prepare(
    region: str,
    channel: str,
    severity: str,
    as_of: str,
    summary: str,
    recommended_action: str,
) -> tuple[dict, tuple[str, str, str]]:
    """Build the exact proposed document and destination without writing."""
    if region not in REGIONS or channel not in CHANNELS or severity not in ("P1", "P2"):
        raise ProposalError(
            "rejected", "Choose one supported region, channel, and severity (P1 or P2)."
        )
    if not isinstance(as_of, str):
        raise ProposalError(
            "rejected", "Use a timezone-aware ISO 8601 as-of timestamp."
        )
    try:
        timestamp = utc_timestamp(as_of).isoformat()
    except ValueError as exc:
        raise ProposalError(
            "rejected", "Use a timezone-aware ISO 8601 as-of timestamp."
        ) from exc
    if any(
        not isinstance(value, str) or not value.strip() or len(value) > 1000
        for value in (summary, recommended_action)
    ):
        raise ProposalError(
            "rejected",
            "Summary and recommended action each require 1 to 1000 characters.",
        )
    fields = {
        "region": region,
        "channel": channel,
        "severity": severity,
        "as_of": timestamp,
        "summary": summary.strip(),
        "recommended_action": recommended_action.strip(),
    }

    load_dotenv()
    project = required_env("GOOGLE_CLOUD_PROJECT")
    database = required_env("FIRESTORE_DATABASE")
    collection = required_env("FIRESTORE_COLLECTION")
    if (
        database != "ops-incidents"
        or "/" in collection
        or collection in (".", "..")
        or collection.startswith("__")
    ):
        raise ProposalError(
            "error", "Check the configured Firestore database and collection."
        )

    evidence = query_ops_data(region, channel, lookback_minutes=60, as_of=timestamp)
    if (
        evidence["status"] != "ok"
        or len(evidence["segments"]) != 1
        or evidence["as_of"] != timestamp
    ):
        raise ProposalError(
            "insufficient_data",
            "A complete 60-minute evidence window could not be verified.",
        )
    (segment,) = evidence["segments"]
    if (segment["region"], segment["channel"]) != (region, channel):
        raise ProposalError(
            "insufficient_data",
            "Observed evidence does not match the proposed segment.",
        )
    end = utc_timestamp(timestamp)
    end = end.replace(minute=end.minute // 15 * 15, second=0, microsecond=0)
    start = end - timedelta(hours=1)
    if (
        segment["observation_end"] != end.isoformat()
        or segment["observation_start"] != start.isoformat()
    ):
        raise ProposalError(
            "insufficient_data",
            "Observed evidence does not cover the requested 60-minute window.",
        )

    policies = _policy_references()
    eligible = _eligible_severity(segment)
    if eligible != severity:
        message = (
            f"RB-001 supports {eligible} for this window. Review a new proposal at that severity."
            if eligible
            else "Observed metrics do not satisfy RB-001 incident conditions."
        )
        raise ProposalError("not_eligible", message)

    identity = {
        **fields,
        "source": segment["source"],
        "observation_start": segment["observation_start"],
        "observation_end": segment["observation_end"],
    }
    incident_id = f"inc-{_digest(identity)}"
    document = {
        "incident_id": incident_id,
        "status": "OPEN",
        **fields,
        "observed_evidence": segment,
        "policy_reference": policies,
    }
    destination = (project, database, collection)
    document["proposal_hash"] = _digest([document, destination])
    return document, destination


def _prepare_result(args: dict) -> tuple[dict, tuple[str, str, str] | None]:
    try:
        return _prepare(**args)
    except ProposalError as exc:
        return {"status": exc.status, "message": str(exc)}, None
    except (ValueError, KeyError, TypeError, OSError, *CLOUD_ERRORS):
        return {
            "status": "error",
            "message": "Could not verify incident configuration, evidence, or policy.",
        }, None


def _approval_key(tool_context: ToolContext) -> str:
    return f"incident_proposal:{tool_context.function_call_id}"


def _write_incident(
    document: dict, destination: tuple[str, str, str], tool_context: ToolContext
) -> dict:
    try:
        if read_only_enabled():
            return {
                "status": "read_only_blocked",
                "message": "Read-only mode blocks Firestore incident writes.",
            }
        if evaluation_mode_enabled():
            return {
                "status": "evaluation_blocked",
                "message": "Evaluation mode blocks Firestore incident writes.",
            }
    except ValueError:
        return {
            "status": "error",
            "message": "Set OPS_EVAL_MODE and OPS_READ_ONLY to 0 or 1 before creating incidents.",
        }

    project, database, collection = destination
    incident_id = document["incident_id"]
    approval = {
        "mechanism": "adk_tool_confirmation",
        "function_call_id": tool_context.function_call_id,
        "invocation_id": tool_context.invocation_id,
    }
    if tool_context.user_id:
        approval["session_user_id"] = tool_context.user_id
    try:
        client = firestore.Client(project=project, database=database)
        reference = client.collection(collection).document(incident_id)
    except (*CLOUD_ERRORS, ValueError):
        return {
            "status": "error",
            "message": "Could not connect to the configured Firestore database.",
        }

    try:
        reference.create(
            {
                **document,
                "approval": approval,
                "created_at": firestore.SERVER_TIMESTAMP,
            },
            timeout=15,
        )
    except AlreadyExists:
        try:
            snapshot = reference.get(timeout=15)
            existing = snapshot.to_dict() if snapshot.exists else None
        except CLOUD_ERRORS:
            return {
                "status": "unknown_outcome",
                "candidate_incident_id": incident_id,
                "message": "Firestore reported an existing record, but its contents could not be verified.",
            }
        if existing and all(
            existing.get(key) == value for key, value in document.items()
        ):
            return {"status": "already_exists", "incident_id": incident_id}
        return {
            "status": "error",
            "message": "An existing incident could not be verified as the same proposal.",
        }
    except (Forbidden, InvalidArgument, NotFound, Unauthorized, GoogleAuthError):
        return {"status": "error", "message": "Firestore rejected incident creation."}
    except CLOUD_ERRORS:
        return {
            "status": "unknown_outcome",
            "candidate_incident_id": incident_id,
            "message": "Firestore did not confirm the write. Retry the same proposal to check for a matching record.",
        }
    return {"status": "created", "incident_id": incident_id}


def create_incident(
    region: str,
    channel: str,
    severity: str,
    as_of: str,
    summary: str,
    recommended_action: str,
    tool_context: ToolContext,
) -> dict:
    """Create one eligible P1 or P2 incident after explicit ADK confirmation.

    Supply the affected segment, a timezone-aware as-of timestamp, a short
    incident summary, and the recommended next action. Use this tool when
    the operator wants to open an incident. It verifies its own evidence.
    """
    if (
        not tool_context.function_call_id
        or not tool_context.tool_confirmation
        or tool_context.tool_confirmation.confirmed is not True
    ):
        return {
            "status": "rejected",
            "message": "Explicit ADK confirmation is required.",
        }
    expected_hash = tool_context.state.get(_approval_key(tool_context))
    if not expected_hash:
        return {
            "status": "rejected",
            "message": "No matching incident proposal was prepared.",
        }
    document, destination = _prepare_result(
        {
            "region": region,
            "channel": channel,
            "severity": severity,
            "as_of": as_of,
            "summary": summary,
            "recommended_action": recommended_action,
        }
    )
    if destination is None:
        return document
    if document["proposal_hash"] != expected_hash:
        return {
            "status": "rejected",
            "message": "The proposal, evidence, or policy changed. Request fresh confirmation.",
        }
    return _write_incident(document, destination, tool_context)


class _ConfirmedIncidentTool(FunctionTool):
    """Attach the verified proposal to ADK's normal confirmation prompt."""

    async def run_async(
        self, *, args: dict[str, Any], tool_context: ToolContext
    ) -> dict:
        if tool_context.tool_confirmation is not None:
            if tool_context.tool_confirmation.confirmed is not True:
                return {
                    "status": "rejected",
                    "message": "Incident creation was not approved.",
                }
            return await super().run_async(args=args, tool_context=tool_context)
        if not tool_context.function_call_id or args.keys() != PROPOSAL_FIELDS:
            return {
                "status": "rejected",
                "message": "The incident proposal is missing required fields or contains unsupported fields.",
            }
        document, destination = await asyncio.to_thread(_prepare_result, args)
        if destination is None:
            return document
        key = _approval_key(tool_context)
        prior_hash = tool_context.state.get(key)
        if prior_hash and prior_hash != document["proposal_hash"]:
            return {
                "status": "rejected",
                "message": "This call already has a different proposal. Start a new confirmation.",
            }
        tool_context.state[key] = document["proposal_hash"]
        tool_context.request_confirmation(
            hint="Review and explicitly approve this exact Firestore incident proposal.",
            payload=document,
        )
        return {"status": "confirmation_required", "proposal": document}


incident_tool = _ConfirmedIncidentTool(create_incident, require_confirmation=True)
