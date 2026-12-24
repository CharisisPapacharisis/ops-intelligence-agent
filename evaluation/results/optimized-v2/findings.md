# Optimized agent development findings

The optimized agent passed **14 of 16 scenarios**, up from **8 of 16** with the same advanced scoring criteria. Operators got more complete explanations of when to escalate and how to approve an incident. The two failed scenarios asked what to do with a risk score (S007) and how many payments succeeded in a previous observation (B001). The latter delivered the correct count, but ADK penalized the absence of a fresh tool call. [Full evaluation summary](../final_summary.md#agent-optimization)

| Metric | Original | Optimized |
|---|---:|---:|
| Development cases evaluated | 16 | 16 |
| Cases passed in ADK | 8 | 14 |
| Cases failed in ADK | 8 | 2 |
| Unevaluated cases | 0 | 0 |
| Cases with fallback | 11/16 | 4/16 |
| Turns with fallback | 11/18 | 4/18 |

The pass-rate target was met. Fallback, where the application rebuilds an answer from verified evidence, fell to 25% of cases. The target was below 20%. Both runs used the same cases, references, frozen data, clock, agent model, and `gemini-3.5-flash` judge configuration with one sample per criterion at `0.8`. Saved predictions show registry version `3` and a cutoff of `0.5` in both runs. A separate model file digest is unavailable for the optimized run. [Original run manifest](../advanced-baseline-v1/run_manifest.json) · [All 16 case outcomes](../final_summary.md#advanced-adk-results-by-case)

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
