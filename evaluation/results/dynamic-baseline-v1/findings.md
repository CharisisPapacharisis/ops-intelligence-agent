# Dynamic development baseline under normal conditions

The original agent passed **one of three** questions about failure rates, latency, and escalation. It reported the failure figures correctly. Its fallback omitted the latency figures and the recommendation to keep monitoring. All three used Northern European card payments from 01:00–02:00 UTC on October 31, 2026, in `ops_live`. The advanced configuration used `gemini-3.5-flash` as judge. The optimized agent's run on this same normal window is the relevant comparison for agent changes. The later degraded run tests adaptation to changed data. [Saved baseline answers and scores](summary.json) · [Optimized dynamic results](../dynamic-optimized-degraded-v2/findings.md)

| Case | Independent reference and delivered result | Semantic | Groundedness | Rubric |
|---|---|---:|---:|---:|
| D001 · Failures | Delivered all four values correctly: 3 failures in 167 transactions, 1.80% observed versus 2.59% baseline. No fallback or extra call. | 1.00 | 1.00 | 0.80 |
| D002 · Latency | Expected 122.2 ms versus 148.2 ms baseline (0.82×). The fallback returned only the two failure rates, omitting all three latency facts. No extra call. | 0.00 | 0.875 | 0.80 |
| D003 · Escalation | the payment degradation policy supported continued monitoring. Volume met both severity gates, but the hourly failure rate, baseline multiple and consecutive-window conditions met neither. The fallback delivered the two failure rates and omitted the decision. An extra prediction call returned unavailable. | 0.00 | 1.00 | 0.00 |

The [Payment Degradation Runbook](../../../data/runbooks/payment-degradation.md) defines the volume, failure rate, baseline comparison, and duration required for escalation. Both fallbacks recorded `malformed_response`. D002 had unexpected fields or shape. D003 had an invalid type for summary, recommendation or limitations. BigQuery succeeded in all three cases, and the runbook retrieval succeeded for D003.

The three recorded sessions contain zero incident creation attempts and zero writes through the incident tool. The frozen static development evalset still matches its baseline SHA-256. The static development, held-out and metadata files all have modification times preceding this run. The dynamic reference snapshot and ADK result files remain in their original run directory.
