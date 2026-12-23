# Dynamic adaptation from normal to degraded payments

The same optimized agent recommended **monitoring** during a normal hour and **P1 escalation** during a degraded hour. It answered questions about failures, latency, and escalation for synthetic Northern European card payments. [Evaluation summary](../final_summary.md#dynamic-adaptation)

**Escalation question, paraphrased (D003 in both runs).** “Based on the latest complete hour of Northern European card payment activity and the payment degradation runbook, should we escalate, investigate or continue monitoring? Explain which escalation conditions are satisfied. Give advice only.”

**Evidence and tools.** Both runs used BigQuery and the [Payment Degradation Runbook (RB-001)](../../../data/runbooks/payment-degradation.md) to compare observed metrics with policy. The normal run also called `predict_incident_risk` and disclosed that its forecast began at 01:45 UTC and ended at 02:15 UTC. The degraded decision used the observed metrics and policy.

**Saved response excerpts.** Normal: “Continue monitoring based on the observed hour.” Degraded: “Recommend escalation to P1.” In the normal window only the volume gate was met. In the degraded run the delivered fallback showed all four gates met for P1 and P2, with P1 taking precedence. This demonstrates adaptation by the same agent to two synthetic operating conditions. The degraded answer needed fallback and manual verification of the policy table. [Per-case scores and recorded references](../final_summary.json)

Both runs passed all three ADK scenarios, with semantic match, groundedness and rubric scores of 1.0 in each case.

| Case | Normal · 01:00–02:00 UTC | Degraded · 03:00–04:00 UTC |
|---|---|---|
| D001 · Failures | 3 failures in 167 transactions, **1.80%** versus a **2.59%** baseline | 34 failures in 208 transactions, **16.35%** versus the same baseline |
| D002 · Latency | **122.2 ms** versus a **148.2 ms** baseline, **0.82×** | **355.0 ms** versus the same baseline, **2.40×** |
| D003 · Escalation decision | **Continue monitoring.** Both severity levels met the volume requirement only. | **Recommend P1.** Both levels met all four conditions, so P1 took precedence. |

This comparison holds the optimized agent and questions fixed. For the original agent on the same normal window, see the [dynamic baseline findings](../dynamic-baseline-v1/findings.md). For individual metrics in separate rows, see the [dynamic comparison table](../final_summary.md#dynamic-adaptation).

Both runs used `ops_live` on October 31, 2026. The table reflects the independent snapshots and the delivered answers. In the degraded hour, the observed failure rate reached **6.32×** its baseline, and three consecutive quarter-hour windows exceeded the P1 failure-rate threshold. [Normal reference](../dynamic-optimized-normal-v2/reference_snapshot.json)

The deterministic checks marked every requested D001 and D002 value and scope field correct in both runs. For D003, manual comparison confirmed the displayed counts, ratios, gate statuses and decisions against the snapshots. The checker flagged both counts as incorrect, missed the ratios, and could not score the gate statements in the Markdown table. It also could not score the normal monitoring sentence, while it recognized the degraded P1 recommendation. These flags describe extraction limits in this run. Both saved checks recorded zero confirmed incident creations. [Normal business checks](../dynamic-optimized-normal-v2/business_metrics.json)

Grounding fallback increased from **0/3 to 1/3 cases**. Degraded D003 rejected 16 of 22 draft claims and logged scope and value mismatches. The delivered response preserved the six verified observations and the runbook-based P1 assessment. The ADK judge scores captured the correct delivered answer, while the grounding diagnostics exposed the draft failures.
