# Dynamic adaptation from normal to degraded payments

The same optimized agent recommended **monitoring** during a normal hour and **P1 escalation** during a degraded hour. It answered questions about failures, latency, and escalation for synthetic Northern European card payments. [Evaluation summary](../final_summary.md#dynamic-adaptation)

> For the latest complete hour of Northern European card payments, should we escalate, investigate, or continue monitoring? Explain which policy conditions were met. Give advice only.

For this escalation question (D003), both runs used BigQuery measurements and the payment degradation policy. The normal run also returned a model forecast for 01:45–02:15 UTC. In the degraded hour, all four conditions supported escalation to P1, the demo's highest severity. [Payment Degradation Runbook (RB-001)](../../../data/runbooks/payment-degradation.md)

## What changed between the two hours

Both runs passed all three ADK scenarios, with semantic match, groundedness and rubric scores of 1.0 in each case.

| Case | Normal · 01:00–02:00 UTC | Degraded · 03:00–04:00 UTC |
|---|---|---|
| D001 · Failures | 3 failures in 167 transactions, **1.80%** versus a **2.59%** baseline | 34 failures in 208 transactions, **16.35%** versus the same baseline |
| D002 · Latency | **122.2 ms** versus a **148.2 ms** baseline, **0.82×** | **355.0 ms** versus the same baseline, **2.40×** |
| D003 · Escalation decision | **Continue monitoring.** Both severity levels met the volume requirement only. | **Recommend P1.** Both levels met all four conditions, so P1 took precedence. |

This comparison holds the optimized agent and questions fixed. For the original agent on the same normal window, see the [dynamic baseline findings](../dynamic-baseline-v1/findings.md). For individual metrics in separate rows, see the [dynamic comparison table](../final_summary.md#dynamic-adaptation).

Both runs used `ops_live` on October 31, 2026. The table reflects the independent snapshots and the delivered answers. In the degraded hour, the observed failure rate reached **6.32×** its baseline, and three consecutive quarter-hour windows exceeded the P1 failure-rate threshold. [Normal reference](../dynamic-optimized-normal-v2/reference_snapshot.json)

## What required manual review

The direct checks verified the requested counts, rates, latency and scope in D001 and D002. In D003, the checker flagged both displayed counts, missed the ratios, and could not read the individual policy conditions from the Markdown table. It recognized the degraded P1 recommendation and missed the normal monitoring sentence. Manual review confirmed the values, conditions and decisions against the saved references. Both saved checks recorded zero confirmed incident creations. [Normal business checks](../dynamic-optimized-normal-v2/business_metrics.json) · [Recorded references and case scores](../final_summary.json)

Grounding fallback increased from **0/3 to 1/3 cases**. Degraded D003 rejected 16 of 22 draft claims and logged scope and value mismatches. The delivered response preserved the six verified observations and the runbook-based P1 assessment. The ADK judge scores captured the correct delivered answer, while the grounding diagnostics exposed the draft failures.
