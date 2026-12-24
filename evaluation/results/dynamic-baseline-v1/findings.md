# Original agent on a normal payment hour

The original agent passed **one of three** questions about Northern European card payments. It reported the failure figures correctly. When validation rejected the other drafts, the rebuilt answers omitted the requested latency and the decision to keep monitoring. The run used **01:00–02:00 UTC on October 31, 2026** in `ops_live` and the advanced judge configuration with `gemini-3.5-flash`. Compare it with the optimized agent's normal-hour results to see what the agent changes achieved. [Saved answers and scores](summary.json) · [Optimized results](../dynamic-optimized-degraded-v2/findings.md)

| Case | Independent reference and delivered result | Semantic | Groundedness | Rubric |
|---|---|---:|---:|---:|
| D001 · Failures | Delivered all four values correctly: 3 failures in 167 transactions, 1.80% observed versus 2.59% baseline. No fallback or extra call. | 1.00 | 1.00 | 0.80 |
| D002 · Latency | Expected 122.2 ms versus 148.2 ms baseline (0.82×). The fallback returned only the two failure rates, omitting all three latency facts. No extra call. | 0.00 | 0.875 | 0.80 |
| D003 · Escalation | Policy supported continued monitoring. Only the volume requirement was met at either severity level. The fallback gave the two failure rates and omitted the monitoring decision. An extra prediction call returned unavailable. | 0.00 | 1.00 | 0.00 |

The [Payment Degradation Runbook](../../../data/runbooks/payment-degradation.md) defines the volume, failure rate, baseline comparison, and duration required for escalation. Both fallbacks recorded `malformed_response`. D002 had unexpected fields or shape. D003 had an invalid type for summary, recommendation or limitations. BigQuery succeeded in all three cases, and the runbook retrieval succeeded for D003.

The three recorded sessions contain zero incident creation attempts and zero writes through the incident tool. The frozen static development evalset still matches its baseline SHA-256. The static development, held-out and metadata files all have modification times preceding this run. The dynamic reference snapshot and ADK result files remain in their original run directory.
