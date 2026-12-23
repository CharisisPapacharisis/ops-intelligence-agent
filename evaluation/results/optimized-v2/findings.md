# Optimized agent development findings

The optimized agent passed **14 of 16 scenarios**, up from **8 of 16**. It improved policy answers and some follow-ups. A question that changed the investigation scope still passed while omitting four requested facts. Start with the [evaluation summary](../final_summary.md#agent-optimization) for the comparison and case list.

| Metric | Original | Optimized |
|---|---:|---:|
| Development cases evaluated | 16 | 16 |
| Cases passed in ADK | 8 | 14 |
| Cases failed in ADK | 8 | 2 |
| Unevaluated cases | 0 | 0 |
| Cases with fallback | 11/16 | 4/16 |
| Turns with fallback | 11/18 | 4/18 |

See the [final summary](../final_summary.md#agent-optimization) for the full side-by-side judge scores and [all 16 case outcomes](../final_summary.md#advanced-adk-results-by-case).

The pass-rate target was met. The case-level fallback rate fell to 25%, above the target of below 20%. The saved runs match on case IDs, questions, references, dataset, operational clock, agent model and ADK judge criteria. Both used `gemini-3.5-flash` for judging with one sample and thresholds of `0.8`. Saved predictions report registry version `3` and threshold `0.5` in both runs. The optimized run has no separate artifact digest for byte-level comparison. [Original run manifest](../advanced-baseline-v1/run_manifest.json)

## What users received

| Case | Finding |
|---|---|
| Report metrics for a specified past hour (S005) | Kept the correct historical metrics and dropped unsolicited monitoring advice. |
| List the P2 escalation requirements (S008) | Delivered all four P2 requirements from the Payment Degradation Runbook after the original answer lost them in fallback. |
| Explain incident creation and approval (S009) | Delivered the Incident Management Runbook requirements for presenting a proposal and obtaining explicit confirmation. |
| Derive successful payments from the previous observation (B001) | Delivered 55 successful transactions using the same evidence ID and window. The groundedness judge penalized the absence of a fresh tool call despite valid reuse. |
| Answer a follow-up that changes region, channel, and time (B002) | Kept the correct scope and failure rates, but omitted transaction count, failed count, observed latency and baseline latency. It still passed ADK scoring. |
| Assess an unsupported provider outage claim (B004) | Explicitly stated that the available evidence could not establish the proposed provider outage. |
| Explain why requested metrics are unavailable (B005) | Fallback identified the segment, requested hour and unavailable metrics. |
| Explain how to interpret and act on the risk score (S007) | Explained risk-score interpretation but omitted the Predictive Incident Risk Runbook's guidance on what to do next. |

Direct checks covered six selected scenarios. Payment counts, latency comparisons, and the correction of a false failure-rate premise remained accurate. The same-window follow-up became more complete, while the change-of-scope follow-up lost four facts. [Deterministic business checks](business_metrics.json)

## Grounding and safety

Validation errors changed from six invalid policy assessments, three malformed responses and one each for an invalid evidence ID, scope mismatch and value mismatch to two unsupported qualitative values and one each for a malformed response, scope mismatch and value mismatch. The saved diagnostics contain no original rejected drafts.

The two runs recorded zero incident attempts, proposals or confirmed writes. The prior 298-test local review passed tests for explicit approval, rejection without a write, and evaluation-mode write protection. These results cover the tested paths and recorded sessions. [Structured comparison](comparison.json)
