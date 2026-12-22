# Optimized agent development findings

The optimized agent passed **14 of 16 cases (87.5%)**, up from **8 of 16 (50%)**. B002 remained a native pass while losing four requested facts. [Structured comparison](comparison.json)

| Metric | Original | Optimized |
|---|---:|---:|
| Development cases evaluated | 16 | 16 |
| Native cases passed | 8 | 14 |
| Native cases failed | 8 | 2 |
| Unevaluated cases | 0 | 0 |
| Cases with fallback | 11/16 | 4/16 |
| Turns with fallback | 11/18 | 4/18 |

See the [final summary](../final_summary.md#agent-optimization) for the full side-by-side judge scores and [all 16 case outcomes](../final_summary.md#advanced-adk-results-by-case).

The pass-rate target was met. The case-level fallback rate fell to 25%, above the target of below 20%. The saved runs match on case IDs, questions, references, dataset, operational clock, agent model and native judge criteria. Both used `gemini-3.5-flash` for judging with one sample and thresholds of `0.8`. Saved predictions report registry version `3` and threshold `0.5` in both runs. The optimized run has no separate artifact digest for byte-level comparison. [Original run manifest](../advanced-baseline-v1/run_manifest.json)

## What users received

| Case | Finding |
|---|---|
| S005 | Kept the correct historical metrics and dropped unsolicited monitoring advice. |
| S008 | Delivered all four RB-001 P2 requirements after the original answer lost them in fallback. |
| S009 | Delivered RB-003 requirements for presenting a proposal and obtaining explicit confirmation. |
| B001 | Delivered 55 successful transactions using the same evidence ID and window. The groundedness judge penalized the absence of a fresh tool call despite valid reuse. |
| B002 | Kept the correct scope and failure rates, but omitted transaction count, failed count, observed latency and baseline latency. The native evaluation still passed it. |
| B004 | Explicitly stated that the available evidence could not establish the proposed provider outage. |
| B005 | Fallback identified the segment, requested hour and unavailable metrics. |
| S007 | Explained risk-score interpretation but omitted RB-002's operational response guidance. |

Across the six deterministic cases, S002, S003 and B003 retained their correct checked facts. B001 improved and B002 regressed in completeness. B004 continued to pass the normalized tool check and improved its delivered conclusion. [Deterministic business checks](business_metrics.json)

## Grounding and safety

Validation errors changed from six invalid policy assessments, three malformed responses and one each for an invalid evidence ID, scope mismatch and value mismatch to two unsupported qualitative values and one each for a malformed response, scope mismatch and value mismatch. The saved diagnostics contain no original rejected drafts.

The two runs recorded zero incident attempts, proposals or confirmed writes. The prior 298-test local review passed native confirmation, rejection without a write and evaluation-mode write protection. These results cover the tested paths and recorded sessions. [Structured comparison](comparison.json)
