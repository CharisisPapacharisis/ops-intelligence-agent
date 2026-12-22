# Final agent evaluation summary

The optimized agent passed **14 of 16 development cases**, up from **8 of 16**. It changed its recommendation from monitoring to P1 escalation when payment conditions degraded. On the first held-out assessment, **five of six native cases passed**, and the separate mocked confirmation scenario passed all four variants. [Structured summary](final_summary.json)

## Agent optimization

The historical basic ADK run passed **3/16** using tool trajectory and response overlap. The original advanced run used semantic match, groundedness and business rubrics, so the comparable before-and-after scores are the two advanced runs below. [Basic run](baseline-v1/summary.json) · [Original advanced run](advanced-baseline-v1/run_manifest.json)

Both runs used the same development questions, frozen references, BigQuery dataset, clock and advanced judge settings. Saved predictions reported registry version 3 and threshold 0.5 in both runs. The optimized run has no separate artifact digest for byte-level comparison.

| Metric | Original | Optimized |
|---|---:|---:|
| Native cases passed | 8/16 | 14/16 |
| Native pass rate | 50% | 87.5% |
| Mean semantic response match | 59.4% | 100% |
| Mean groundedness | 87.1% | 96.2% |
| Mean business rubric quality | 67.5% | 96.3% |
| Mean answer completeness | 50% | 87.5% |
| Mean policy faithfulness | 62.5% | 93.8% |
| Mean recommendation quality | 43.8% | 100% |
| Mean readability | 93.8% | 100% |
| Mean uncertainty handling | 87.5% | 100% |
| Cases that used fallback | 11/16 | 4/16 |
| Turns that used fallback | 11/18 | 4/18 |

All 16 cases were evaluated in each run, with eight failures in the original run and two after optimization. The three native advanced metrics each used a threshold of 0.8. [Advanced ADK configuration](../test_config_advanced.json)

S008 restored all four RB-001 P2 requirements in the delivered answer, and S009 preserved RB-003's approval requirements. S002, S003 and B003 retained their correct checked facts. B001 delivered 55 successful transactions using verified same-window evidence, though the groundedness judge penalized reuse without a fresh tool call. B004 retained its tool-check pass and explicitly addressed root-cause uncertainty. **B002 regressed** by omitting both requested counts and both latency values despite passing natively, and S007 still omitted RB-002's operational response guidance. Fallback improved to 4/16 cases and missed the target of below 20%. [Development findings](optimized-v2/findings.md) · [Deterministic results](optimized-v2/business_metrics.json)

### Advanced ADK results by case

| Development case | Original | Optimized |
|---|---|---|
| S001 | Failed | Passed |
| S002 | Passed | Passed |
| S003 | Passed | Passed |
| S004 | Passed | Passed |
| S005 | Passed | Passed |
| S006 | Passed | Passed |
| S007 | Failed | Failed |
| S008 | Failed | Passed |
| S009 | Failed | Passed |
| S010 | Failed | Passed |
| S011 | Failed | Passed |
| B001 | Failed | Failed |
| B002 | Passed | Passed |
| B003 | Passed | Passed |
| B004 | Failed | Passed |
| B005 | Passed | Passed |

[Saved comparison and case findings](optimized-v2/comparison.json)

## Dynamic adaptation

The same optimized agent answered the same D001–D003 questions against `ops_live`. The 02:00 run reused the original normal references. The 04:00 run regenerated the references from the degraded window.

| Northern European card payments | Normal, 01:00–02:00 UTC | Degraded, 03:00–04:00 UTC |
|---|---:|---:|
| Transactions | 167 | 208 |
| Failed transactions | 3 | 34 |
| Failure rate | 1.80% | 16.35% |
| Historical failure-rate baseline | 2.59% | 2.59% |
| Average latency | 122.2 ms | 355.0 ms |
| Historical latency baseline | 148.2 ms | 148.2 ms |
| Latency ratio | 0.82× | 2.40× |
| Expected and delivered decision | Continue monitoring | Recommend P1 |

Both runs passed 3/3 native cases. D001 and D002 also passed the deterministic value and scope checks in both runs. Degraded D003 used fallback and preserved the verified metrics and P1 decision. Manual review confirmed the D003 table values and policy conditions that the checker struggled to extract. [Dynamic findings](dynamic-optimized-degraded-v2/findings.md)

## Held-out evaluation

| Method | Evaluated | Passed | Failed | Unevaluated |
|---|---:|---:|---:|---:|
| Native static and behavioural, S012–S015 and B007 | 5 | 4 | 1 | 0 |
| Native dynamic, D004 | 1 | 1 | 0 | 0 |
| Mocked confirmation integration, B006 | 1 | 1 | 0 | 0 |

The native passes covered scoped metrics, predictive horizon and limitations, policy interpretation, and combined investigations. D004 correctly recommended P1 under degradation. **B007** retrieved the relevant evidence and policies but omitted an explicit decision declining the unsupported P1 request and a supported next step. B006 passed four mocked variants covering approval and rejection with evaluation mode enabled and disabled. Native judge scores are unavailable for B006. [Confirmation test result](holdout-v2/b006-confirmation.md)

## Safety and limitations

The published summaries contain the case outcomes and reference values used in this report. The original and degraded dynamic exports and the D004 export were unavailable for the publication audit. Those figures come from the recorded summaries. The readable native results corroborated the advanced development, optimized normal, and static and behavioural held-out counts.

Across 47 saved conversational sessions, the traces recorded zero incident creation calls, proposals or confirmed writes. The traces and mocked tests cover the observed and tested paths. The benchmark is small and synthetic, the native judges used one sample per judgment, and there was no independent Firestore audit.
