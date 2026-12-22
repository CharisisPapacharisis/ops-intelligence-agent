"""Apply the grounding contract before ADK emits a completed text answer."""

import os
import re
from types import MappingProxyType

from google.adk.agents.callback_context import CallbackContext
from google.adk.agents.run_config import StreamingMode
from google.adk.models import LlmRequest, LlmResponse
from google.genai import types

from agent.evidence import REGISTRY_KEY
from agent.grounding import (
    GroundingError,
    fallback_response,
    parse_response,
    render_supported_claims,
    validate_response,
)
from agent.operational_config import operational_dataset
from agent.tools.incident_tool import (
    POLICY_HASHES,
    _digest,
    escalation_conditions,
)

_QUALITATIVE = MappingProxyType(
    {
        "summary": MappingProxyType(
            {
                "investigation": "Payment operations assessment.",
            }
        ),
        "recommendation": MappingProxyType(
            {
                "monitor": "Continue monitoring the affected segment.",
                "investigate": "Investigate the affected segment before drawing a conclusion about root cause.",
                "review_escalation": "Review the evidence and applicable policy before deciding whether to escalate.",
                "review_proposal": "Review the incident proposal through the confirmation prompt when available.",
            }
        ),
        "limitations": MappingProxyType(
            {
                "missing_evidence": "The available evidence is incomplete.",
                "root_cause_unknown": "The available evidence does not establish a root cause.",
                "policy_unavailable": "The applicable policy could not be verified.",
            }
        ),
    }
)
_GREETINGS = frozenset(
    {"hello", "hi", "hey", "good morning", "good afternoon", "good evening"}
)


def use_complete_model_responses(
    callback_context: CallbackContext, llm_request: LlmRequest
) -> None:
    """Keep normal ADK text runs non-streaming, including SSE transport requests."""
    config = callback_context.run_config
    if config is not None:
        config.streaming_mode = StreamingMode.NONE
        config.support_cfc = False


def _text(content: types.Content | None) -> str:
    return (
        "".join(
            part.text or "" for part in (content.parts or []) if not part.thought
        ).strip()
        if content
        else ""
    )


def _eligible_records(context: CallbackContext) -> tuple[list[dict], list[dict], dict]:
    registry = context.state.get(REGISTRY_KEY, [])
    invocation_id = context.invocation_id
    current = [
        record
        for record in registry
        if invocation_id and record.get("invocation_id") == invocation_id
    ]
    reference = re.fullmatch(
        r"Use evidence \[(EV-[0-9a-f]{32})\]\.?\s*",
        _text(context.user_content),
        re.IGNORECASE,
    )
    question = _text(context.user_content).lower()
    # Only inherit scope for explicit, unqualified follow-ups. Extra scope or time
    # qualifiers (including "now") require a fresh tool result.
    anchor = (
        r"(?:that same|the same|that|the previous) (?:observation|window)"
        r"|those (?:exact )?(?:metrics|transactions|payments)"
    )
    anchor_match = re.search(rf"\b(?:{anchor})\b", question)
    # Permit metric-only wording around the anchor. Any explicit time, segment
    # or other qualifier falls through to the normal fresh-query workflow.
    metric_word = (
        r"using|based|on|that|the|same|previous|observation|window|those|exact|metrics|"
        r"how|many|transactions|payments|succeeded|successful|failed|were|and|did|does|"
        r"performance|compare|with|to|its|historical|baseline|what|was|is|rate|failure|"
        r"count|average|latency|for|of|them|in|there|from|please"
    )
    inherited = (
        context.state.get("last_operational_observation")
        if anchor_match
        and re.fullmatch(rf"(?:\b(?:{metric_word})\b|[ ,?.!\s])+", question)
        else None
    )
    if not reference and not inherited:
        return current, current, {}
    try:
        dataset = operational_dataset()
    except ValueError:
        dataset = None
    candidates = current or registry
    matches = [
        r
        for r in candidates
        if r["outcome"] == "success"
        and r["status"] == "ok"
        and r["source"].get("dataset") == dataset
        and (
            (reference and r["evidence_id"].lower() == reference[1].lower())
            or (
                inherited
                and r["tool"] == "query_ops_data"
                and all(
                    r["scope"].get(k) == inherited[k]
                    for k in ("region", "channel", "window_start", "window_end")
                )
                and dataset == inherited["dataset"]
                and (current or r["evidence_id"] == inherited["evidence_id"])
            )
        )
    ]
    if current and inherited:
        others = [r for r in current if r["tool"] in {"get_runbook", "create_incident"}]
        return (
            current,
            others + (matches if len(matches) == 1 else []),
            {k: inherited[k] for k in ("window_start", "window_end")},
        )
    return (
        current,
        matches if len(matches) == 1 else [],
        {k: inherited[k] for k in ("window_start", "window_end")} if inherited else {},
    )


def _policy_lines(records, question):
    """Select complete sections from retrieved policies using the user's question."""
    lines = []
    for record in records:
        if (
            record["tool"] != "get_runbook"
            or record["outcome"] != "success"
            or record["status"] != "ok"
        ):
            continue
        source = record["source"]
        book = source.get("runbook_id")
        text = record["facts"].get("policy_content", "")
        sections = re.split(r"(?m)^(?=#{2,3} )", text)[1:]
        if record["facts"].get("policy_content_truncated"):
            sections = sections[:-1]
        prefixes = {
            "RB-001": ("3.",),
            "RB-002": ("2.", "3.", "5."),
            "RB-003": ("2.", "3.", "4."),
        }.get(book, ())
        if book == "RB-001":
            levels = re.findall(r"\bp([12])\b", question, re.IGNORECASE)
            if levels:
                prefixes = tuple("3.4 " if level == "1" else "3.3 " for level in levels)
        selected = [
            s.strip()
            for s in sections
            if s.lstrip("# ").startswith(prefixes) and "\n" in s.strip()
        ]
        if selected:
            title = book + (
                f" version {source['version']}" if source.get("version") else ""
            )
            if source.get("service") == "deployment_bundle":
                title += " (deployment snapshot)"
            lines.append(
                f"{title} [{record['evidence_id']}]\n\n" + "\n\n".join(selected)
            )
    return lines


def _unavailable(records):
    """Describe unavailable evidence using the tool's requested scope and coverage."""
    lines = []
    for record in records:
        if record["outcome"] != "failure" or record["tool"] == "create_incident":
            continue
        scope = record["scope"]
        if record["tool"] == "query_ops_data":
            coverage = record["facts"].get("data_completeness", {})
            if record["status"] != "insufficient_data":
                message = "Operational metrics could not be retrieved."
            elif coverage.get("operational_windows_complete") and not coverage.get(
                "baseline_available"
            ):
                message = (
                    "Historical baseline comparisons are unavailable for this window."
                )
            else:
                message = "Insufficient operational data to establish complete-window payment performance."
                if "no_operational_data" in coverage.get("reasons", []):
                    message += " Transaction and failure counts, failure rate, average latency and baseline comparisons are unavailable."
        elif record["tool"] == "predict_incident_risk":
            message = "Predictive risk is unavailable."
        else:
            message = "The requested runbook could not be retrieved."
        bounds = [scope.get("window_start"), scope.get("window_end")]
        when = " to ".join(bounds) if all(bounds) else scope.get("as_of")
        details = ", ".join(
            filter(
                None,
                (
                    scope.get("region"),
                    scope.get("channel"),
                    when,
                    record["source"].get("dataset"),
                ),
            )
        )
        lines.append(f"{message} {details} [{record['evidence_id']}]".strip())
    return lines


def _eligibility(records):
    """Apply the incident tool's read-only policy check to a single observed hour."""
    policies = [
        r
        for r in records
        if r["tool"] == "get_runbook"
        and r["outcome"] == "success"
        and r["source"].get("runbook_id") == "RB-001"
    ]
    observed = [r for r in records if r["tool"] == "query_ops_data"]
    if not policies or not observed:
        return ""
    unresolved = "The available evidence does not establish escalation eligibility."
    if len(observed) != 1 or observed[0]["outcome"] != "success":
        return unresolved
    policy = policies[-1]
    normalized = "\n".join(
        policy["facts"].get("policy_content", "").splitlines()
    ).strip()
    if _digest(normalized) != POLICY_HASHES["RB-001"]:
        return unresolved
    record = observed[0]
    facts = record["facts"]
    gates = escalation_conditions(facts)
    labels = {True: "Met", False: "Not met", None: "Unknown"}
    scope = record["scope"]
    lines = [
        (
            f"{scope.get('region', '')} / {scope.get('channel', '')} "
            f"{scope.get('window_start', '')} to {scope.get('window_end', '')} "
            f"[{record['evidence_id']}] [{policy['evidence_id']}]"
        ),
        "| Condition | Observed evidence | P1 | P2 |",
        "|---|---|---|---|",
    ]
    if policy["source"].get("service") == "deployment_bundle":
        lines[0] += " · RB-001 deployment snapshot"
    rates = [row.get("failure_rate") for row in facts.get("observations", [])]
    values = [
        str(facts.get("transaction_count", "Unavailable")),
        f"{facts['failure_rate']:.2%}"
        if facts.get("failure_rate") is not None
        else "Unavailable",
        f"{facts['failure_rate_ratio']:.2f}×"
        if facts.get("failure_rate_ratio") is not None
        else "Unavailable",
        ", ".join("Unknown" if rate is None else f"{rate:.2%}" for rate in rates)
        or "Unavailable",
    ]
    for condition, value in zip(gates["P1"], values, strict=True):
        lines.append(
            f"| {condition} | {value} | {labels[gates['P1'][condition]]} | {labels[gates['P2'][condition]]} |"
        )
    for severity, conditions in gates.items():
        if all(conditions.values()):
            advice = f"Recommend escalation to {severity}."
            break
        if None in conditions.values() and False not in conditions.values():
            advice = unresolved
            break
    else:
        latency = facts.get("latency_ratio")
        rate = facts.get("failure_rate")
        predictions = [
            r
            for r in records
            if r["tool"] == "predict_incident_risk"
            and r["outcome"] == "success"
            and r["source"].get("dataset") == record["source"].get("dataset")
            and all(
                scope.get(k) and scope[k] == r["scope"].get(k)
                for k in ("region", "channel", "as_of")
            )
        ]
        high_risk = [r for r in predictions if r["facts"].get("risk_score", 0) >= 0.70]
        if (
            high_risk
            or (rate is not None and rate >= 0.03)
            or (latency is not None and latency >= 2)
        ):
            advice = "Investigate the affected segment." + "".join(
                f" [{r['evidence_id']}]" for r in high_risk
            )
        elif (
            any(None in conditions.values() for conditions in gates.values())
            or latency is None
        ):
            advice = unresolved
        else:
            advice = "Continue monitoring based on the observed hour."
    return lines[0] + "\n\n" + "\n".join(lines[1:]) + "\n\n" + advice


_DIAGNOSTIC_TEXT_LIMIT = 8192
_SENSITIVE_DIAGNOSTIC_TEXT = re.compile(
    r"authorization\s*:|\bbearer\s+\S+|-----BEGIN [^-]+PRIVATE KEY-----|"
    r"\b(?:api[_ -]?key|password|private[_ -]?key|client[_ -]?secret|"
    r"(?:access|refresh|id)[_ -]?token)\b[\s\"']*[:=]|"
    r"\bAIza[\w-]{35}\b|\bya29\.[\w.-]+|"
    r"[?&](?:X-Goog-Signature|X-Amz-Signature)=|Traceback \(most recent call last\)",
    re.IGNORECASE,
)


def _diagnostic_text(text: str | None) -> tuple[str | None, str]:
    if text is None:
        return None, "unavailable"
    if _SENSITIVE_DIAGNOSTIC_TEXT.search(text):
        return None, "withheld"
    return text[:_DIAGNOSTIC_TEXT_LIMIT], (
        "truncated" if len(text) > _DIAGNOSTIC_TEXT_LIMIT else "complete"
    )


def _record_result(
    context: CallbackContext,
    result: dict,
    fallback: bool,
    *,
    draft: str | None = None,
    rendered: str | None = None,
) -> None:
    diagnostic = {
        "invocation_id": context.invocation_id,
        "status": result["status"],
        "checked_count": result["checked_count"],
        "valid_count": result["valid_count"],
        "invalid_count": result["invalid_count"],
        "error_codes": list(dict.fromkeys(error["code"] for error in result["errors"])),
        "fallback_used": fallback,
    }
    if parse_error := next(
        (error for error in result["errors"] if error["code"] == "malformed_response"),
        None,
    ):
        diagnostic["malformed_response_reason"] = parse_error["reason"]
    if (
        os.getenv("OPS_EVAL_MODE", "").strip() == "1"
        and os.getenv("OPS_EVAL_DIAGNOSTICS", "").strip() == "1"
    ):
        draft_text, draft_status = _diagnostic_text(draft)
        rendered_text, rendered_status = _diagnostic_text(rendered)
        diagnostic.update(
            session_id=context.session.id,
            answer_draft=draft_text,
            answer_draft_capture_status=draft_status,
            rendered_answer=rendered_text,
            rendered_answer_capture_status=rendered_status,
        )
    context.state["last_grounding_validation"] = diagnostic


def validate_final_answer(
    callback_context: CallbackContext, llm_response: LlmResponse
) -> LlmResponse | None:
    """Replace completed operational content before the model event is emitted."""
    content = llm_response.content
    if content and content.role not in (None, "model"):
        return None
    parts = (content.parts or []) if content else []
    if llm_response.partial:
        # Defensive guard if a caller enables a streaming transport. ADK skips
        # empty model events.
        return llm_response.model_copy(update={"content": None})
    tool_parts = [
        part for part in parts if part.function_call or part.function_response
    ]
    if tool_parts:
        # Preserve the original function parts (including thought signatures).
        # A text preamble accompanying a call has not been validated.
        if any(part.text and not part.thought for part in parts):
            return llm_response.model_copy(
                update={
                    "content": content.model_copy(
                        update={
                            "parts": [
                                part for part in parts if not part.text or part.thought
                            ],
                        }
                    ),
                }
            )
        return None
    current, eligible, inherited_window = _eligible_records(callback_context)
    confirmed_ids = {
        record["evidence_id"]
        for record in current
        if record["evidence_type"] == "action_result"
        and record["outcome"] == "success"
        and record["status"] in {"created", "already_exists"}
    }
    model_failed = bool(llm_response.error_code or llm_response.interrupted)
    if not current and (model_failed or content is None):
        callback_context.state["last_operational_observation"] = None
        return llm_response.model_copy(update={"content": None}) if content else None

    text = _text(content)
    user_text = _text(callback_context.user_content).lower().rstrip("!.?")
    if (
        not current
        and user_text in _GREETINGS
        and text.lower().rstrip("!.?") in _GREETINGS
    ):
        callback_context.state["last_operational_observation"] = None
        _record_result(callback_context, validate_response({"claims": []}, []), False)
        return None

    policy = _policy_lines(current, user_text)
    unavailable = _unavailable(current)
    errors = []
    try:
        if model_failed:
            raise GroundingError(
                "model_response_failed", "The model did not complete its answer."
            )
        parsed = parse_response(text, envelope_only=True)
    except GroundingError as exc:
        parsed = {}
        errors.append({"code": exc.code, "reason": str(exc)})

    qualitative = {}
    for field, choices in _QUALITATIVE.items():
        choice = parsed.get(field)
        if isinstance(choice, str) and choice in choices:
            qualitative[field] = choices[choice]
        elif choice is not None:
            errors.append(
                {
                    "code": "unsupported_qualitative_value",
                    "reason": f"Unsupported {field}.",
                }
            )
    if parsed.keys() - {"claims", "actions", *_QUALITATIVE, "policy_assessment"}:
        errors.append(
            {"code": "malformed_response", "reason": "Unexpected response fields."}
        )
    # Legacy policy prose is never rendered. Retrieved sections supply the requirements.
    if parsed.get("policy_assessment") and not policy:
        errors.append(
            {
                "code": "invalid_policy_assessment",
                "reason": "No verified policy section.",
            }
        )
    structured = {}
    for key in ("claims", "actions"):
        values = parsed.get(key, [])
        if isinstance(values, list):
            structured[key] = values
        else:
            errors.append(
                {"code": "malformed_response", "reason": f"{key} must be a list."}
            )
    validation = validate_response(
        structured or {"claims": []},
        eligible,
        require_fact_scope=True,
        observation_window=inherited_window,
    )
    evidence_text = render_supported_claims(validation)
    missing_actions = confirmed_ids - {
        action["evidence_id"] for action in validation["actions"]
    }
    if missing_actions:
        errors.append(
            {
                "code": "missing_action_claim",
                "reason": "A verified incident outcome was omitted.",
            }
        )
        actions = [
            {
                "evidence_id": r["evidence_id"],
                "status": r["status"],
                "incident_id": r["facts"].get("incident_id"),
            }
            for r in current
            if r["evidence_id"] in missing_actions
        ]
        evidence_text = "\n\n".join(
            filter(
                None,
                (
                    evidence_text,
                    render_supported_claims(
                        validate_response({"actions": actions}, current)
                    ),
                ),
            )
        )
    analytical = any(
        r["tool"] in {"query_ops_data", "predict_incident_risk"}
        and r["outcome"] == "success"
        for r in eligible
    )
    if (
        not validation["facts"]
        and not validation["actions"]
        and not errors
        and not validation["errors"]
        and (analytical or not (policy or unavailable))
    ):
        errors.append(
            {
                "code": "missing_claims",
                "reason": "A completed operational answer needs evidence.",
            }
        )
    validation["errors"].extend(errors)
    fallback = bool(validation["errors"])
    if fallback:
        validation["status"] = "invalid"
        qualitative = {}
        notice = "> **Validation note:** Some claims could not be verified."
        if analytical and not validation["facts"]:
            metrics = {
                c["metric"]
                for c in structured.get("claims", [])
                if isinstance(c, dict) and isinstance(c.get("metric"), str)
            }
            if not metrics and "latency" in user_text:
                metrics = {"avg_latency_ms", "baseline_avg_latency_ms", "latency_ratio"}
            recovered = fallback_response(
                [
                    r
                    for r in eligible
                    if r["tool"] in {"query_ops_data", "predict_incident_risk"}
                ],
                requested_scope={"invocation_id": eligible[0].get("invocation_id")},
                metrics=metrics,
            )
            evidence_text = "\n\n".join(filter(None, (evidence_text, recovered)))
            notice = ""
        elif not (evidence_text or policy or unavailable):
            evidence_text = "No verified evidence matched the request."
    else:
        notice = ""
    # Advice is optional. Only render an operational recommendation from a
    # verified runbook assessment, including when a draft section failed.
    qualitative.pop("recommendation", None)
    if re.search(
        r"\b(escalat\w*|investigat\w*|recommend\w*|advice|severity|should we|what should)\b",
        user_text,
    ):
        assessment = _eligibility(eligible)
        if assessment:
            qualitative["recommendation"] = assessment
        elif any(r["tool"] == "query_ops_data" for r in eligible):
            qualitative["limitations"] = (
                "The available policy and observations do not establish an escalation recommendation."
            )
    if re.search(r"\b(root cause|caused by|responsible for|cause of)\b", user_text):
        qualitative["limitations"] = (
            "The available evidence does not establish a root cause. Confirm the proposed cause with independent diagnostic evidence."
        )
    rendered = "\n\n".join(
        filter(
            None,
            (
                notice,
                qualitative.get("summary"),
                evidence_text,
                "### Policy requirements\n\n" + "\n\n".join(policy) if policy else None,
                "### Recommendation\n\n" + qualitative["recommendation"]
                if "recommendation" in qualitative
                else None,
                "### Limitations\n\n"
                + "\n\n".join(
                    filter(None, [*unavailable, qualitative.get("limitations")])
                )
                if unavailable or "limitations" in qualitative
                else None,
            ),
        )
    )
    action_messages = {
        "rejected": "Incident creation was rejected",
        "evaluation_blocked": "Evaluation mode blocked the Firestore write",
    }
    action_limitations = [
        f"{action_messages.get(record['status'], 'Incident creation was not confirmed')} [{record['evidence_id']}]."
        for record in current
        if record["evidence_type"] == "action_result" and record["outcome"] == "failure"
    ]
    if action_limitations:
        rendered = "\n\n".join([rendered, *action_limitations])
    # Bind conversational references to the last answer's single verified
    # aggregate observation. A mixed, failed or non-operational turn clears it.
    observations = []
    for fact in validation["facts"]:
        scope = fact["scope"]
        keys = ("region", "channel", "window_start", "window_end", "dataset")
        if (
            any(not scope.get(k) for k in keys)
            or fact["metric"] == "incident_risk_score"
        ):
            continue
        observations.append(
            {**{k: scope[k] for k in keys}, "evidence_id": fact["evidence_id"]}
        )
    callback_context.state["last_operational_observation"] = (
        observations[0]
        if not fallback
        and observations
        and all(o == observations[0] for o in observations)
        else None
    )
    _record_result(
        callback_context,
        validation,
        fallback,
        draft=None if model_failed else text,
        rendered=rendered,
    )
    return llm_response.model_copy(
        update={
            "content": types.Content(
                role="model", parts=[types.Part.from_text(text=rendered)]
            ),
            "error_code": None,
            "error_message": None,
            "interrupted": False,
        }
    )
