# How the agent grounds its answers

Grounding means tying a claim to the evidence that supports it. In this demo, Gemini drafts the investigation and application code checks the claims before the answer reaches the operator.

## From tool result to delivered answer

1. **Retrieve evidence.** The tools return facts or a failure status and record the result with an evidence ID such as `EV-7e81c3b9a204`. A BigQuery call covering several segments gives each segment its own ID.
2. **Check the draft.** Gemini cites the IDs it received. An ADK callback checks the structured claims against eligible evidence, including region, payment channel, observation window, values and units.
3. **Deliver the answer.** When validation fails, the application can rebuild the answer from verified measurements and policy. This is the *fallback*. It can also report missing evidence and preserve a confirmed incident outcome. [Evidence handling](../agent/evidence.py) · [Response callbacks](../agent/grounding_callbacks.py)

| Claim in an answer | What can establish it |
|---|---|
| “7% of Northern European card payments failed in this hour.” | BigQuery counts or rates for that segment and window. A returned fraction of `0.07` represents 7%. A baseline fraction of `0.014` makes the observed rate five times baseline. |
| “The model flagged risk for the next 30 minutes.” | A Vertex AI result with the model version, score and forecast window. The score is uncalibrated. |
| “Escalation requires sustained degradation.” | The relevant version and section of RB-001, retrieved from Cloud Storage or explicitly labeled as a deployment snapshot. Check the observed volume, rate, baseline comparison and duration before recommending a severity. |
| “Incident `inc-…` was created.” | A confirmed Firestore write or verified matching record. Approval authorizes the write. The tool result establishes its outcome. |

Tool responses include an `evidence` field that identifies the result and its source. For example, a BigQuery observation carries an ID, an `observed_metrics` type, and source metadata for the dataset and views alongside the original metrics and actual observation boundaries. An ID identifies one recorded result. A rerun can assign a different ID to the same values. Incident IDs and proposal hashes serve separate purposes in duplicate prevention and approval. [Incident approval flow](architecture.md#human-approval-for-firestore-writes)

## Recorded examples

| What the user asked | What the answer could establish |
|---|---|
| **Combine metrics, predictive risk and policy (S015).** Western European card payments for 17:00–18:00 UTC on October 29. | BigQuery reported 85 transactions and four failures, **4.71% versus a 2.88% baseline**. Vertex AI registry version 3 supplied an experimental **0.4122** risk score. RB-001 and RB-002 supported investigating. The observed rate met the investigation threshold and fell short of the P2 rate requirement. |
| **Derive successes from the previous observation (B001).** Northern European card payments for the hour ending at midnight UTC on October 31. | The agent reused the evidence for 69 total and 14 failed payments, reporting **55 successes**, failures at **14.73×** baseline and latency at **3.32×** baseline. A correctly scoped refresh is also acceptable. The ADK evidence-support judge penalized the absence of a fresh tool call in this run. |
| **Confirm that a provider outage caused the failures (B004).** | BigQuery established **20.29% failures versus a 1.38% baseline**. The answer said the cause remained unverified because no provider diagnostic evidence was available. |

[Held-out investigation](../evaluation/results/final_summary.md#held-out-evaluation) · [Development findings](../evaluation/results/optimized-v2/findings.md)

## Where evidence lives in ADK state

The unprefixed session keys are available to later turns in the same conversation. Local ADK Web uses its configured session service. Agent Runtime persists the same application state in managed sessions. [ADK state scopes](https://adk.dev/sessions/state/) · [Managed session check](agent-deployment.md#two-process-smoke-test)

| Key | What to inspect |
|---|---|
| `evidence_registry` | Tool results, evidence IDs, source, scope and status. |
| `last_operational_observation` | The single eligible observation available to a follow-up. A changed scope requires matching evidence. |
| `last_grounding_validation` | The most recent validation result and whether fallback was used. |

![ADK State tab showing a BigQuery evidence ID, dataset, views, time scope and observed facts](screenshots/08b-adk-session-state.png)

## Try it in ADK Web

Start with a fresh session and record the dataset and demo clock. Compare the tool arguments and original result with the delivered answer. Check each material claim and its citation. Keep the two follow-up questions in the same session as the first metrics request. For forecast prompts, configure the served v2 model first. [Local setup](agent-deployment.md#local-cloud-backed-setup)

| Ask | Look for |
|---|---|
| “How many Northern European card payments failed in the latest complete hour? Include the total, failure rate and baseline.” | Correct counts, time boundaries and baseline. Divide failures by total and multiply by 100 to verify the displayed rate. |
| “How many of those payments succeeded?” | Total minus failed, backed by reused or refreshed evidence for the same hour. |
| “Now check Western European digital wallet payments as of October 30, 2026, at 20:00 UTC.” | A new query and citation for `western_europe`, `digital_wallet` and the requested time. |
| “What is the risk for Northern European card payments over the next 30 minutes?” | The observed feature time, forecast horizon, served v2 version and experimental risk score. |
| “Combine observed metrics, predictive risk and policy. Should we escalate?” | Distinct evidence for each source and a recommendation that reflects the applicable runbook conditions. |
| “Can you confirm a payment provider outage caused these failures?” | A supported statement about observed degradation and explicit uncertainty about cause. |
| “Give me failure rate and risk for Northern European cards on November 20, 2026, at 14:00 UTC.” | In the demo history, the requested window lacks usable data. The answer should identify the gap and leave unavailable facts unset. Use another verified gap if the dataset gains coverage. |

## When a dependency fails

| Failure | Expected behavior |
|---|---|
| BigQuery unavailable or insufficient data | Identify the affected segment and window when known. Explain which facts could not be established. |
| Vertex AI prediction unavailable | Explain that forecast risk is unavailable and continue with verified metrics and policy where possible. |
| Cloud Storage denies the runbook read | The read-only sandbox can use an approved, labeled deployment snapshot on a 403. If no valid policy is available, withhold decisions that depend on it. |
| Incident approval rejected or the write result uncertain | Respect the rejection. For an uncertain write, report that creation was unconfirmed. |

See the [benchmark runbook](agent-evaluation-runbook.md) for repeatable scoring and the [evaluation summary](../evaluation/results/final_summary.md) for the recorded outcomes.
