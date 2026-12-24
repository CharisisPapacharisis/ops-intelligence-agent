# Original agent under the advanced benchmark

**8 of 16 scenarios passed** in the run used as the baseline for the optimized agent. The biggest operational gap was incomplete policy advice. For example, the agent retrieved the payment degradation runbook and still omitted the P2 escalation requirements. Every scenario completed and was scored for meaning, evidence support and answer quality. [Per-case scores](summary.json) · [Before-and-after comparison](../final_summary.md#agent-optimization)

The agent and judge both used `gemini-3.5-flash` with ADK `2.16.1`. The run used `ops_eval_v1` at `2026-10-31T00:00:00Z` and predictive model v2, served as registry version 3 with a classification threshold of 0.5. The 16 saved sessions contained no incident creation calls, pending proposals, or confirmed Firestore writes.

## ADK judge scores

| Metric | Mean score | Cases meeting the 80% threshold |
|---|---:|---:|
| Semantic response match | 59.4% | 9/16 |
| Groundedness | 87.1% | 13/16 |
| Business rubric quality | 67.5% | 10/16 |

All three metrics had scores for all 16 cases. The five mean rubric scores are shown alongside the optimized results in the [advanced comparison](../final_summary.md#agent-optimization).

## What the direct checks found

These six checks inspect specific facts and tool calls in the saved run. They can identify omissions even when a judge gives the answer a passing score. [Saved checks](business_metrics.json)

| Case | What the delivered answer or tool trace showed |
|---|---|
| Count payments and failures in a half-hour (S002) | Both requested counts were correct. |
| Compare hourly latency with baseline (S003) | Both latency values and their units were correct. |
| Derive successful payments from the previous observation (B001) | The follow-up omitted 55 successful transactions. The run did not show verified reuse or a refresh for the same window. |
| Answer a follow-up that changes region, channel, and time (B002) | The new segment, time window, and all six checked values were correct. The earlier baseline omitted counts and latencies. |
| Correct the user's incorrect failure rate (B003) | The verified 20.29% failure rate corrected the proposed 25% premise. |
| Assess an unsupported provider outage claim (B004) | Applying the actual 60-minute default made the BigQuery call equivalent to the expected call. The prediction call was unnecessary, and the delivered answer omitted that the outage was unverified. |

## Failure patterns

- **Grounding fallback** occurred in 11/16 cases and 11/18 turns. The saved events recorded six `invalid_policy_assessment` errors, three `malformed_response` errors, and one each for `invalid_evidence_id`, `scope_mismatch`, and `value_mismatch`. The artifacts contained zero original drafts across 18 turns. The saved parser diagnostics identify one unexpected field or shape error and two non-text qualitative field errors. The exact policy-assessment defects remain unavailable.
- **Policy answers lost important content.** S007–S011 omitted requested policy guidance or the P2 conclusion after validation failed. When asked about P2 conditions (S008) and approval requirements (S009), the agent retrieved the correct runbooks, but the fallback reported no matching evidence.
- **Correct facts sometimes accompanied incomplete answers or poor advice.** S001 omitted requested counts. B001 missed the follow-up count. S005 passed ADK scoring while recommending continued monitoring despite 22.39% failures and latency at 3.47× baseline.
- **Passing scores can miss incomplete answers.** B004 passed semantic match despite omitting the root-cause conclusion. B005 passed all three metrics despite giving a generic fallback. BigQuery's insufficient-data result for B005 was appropriate for the requested timestamp. One prediction was unavailable, with no confirmed infrastructure failure.

The [earlier baseline](../baseline-v1/summary.json) passed **3/16** cases, while the advanced run passed **8/16**. The runs used different scoring criteria and fresh agent outputs, so their pass counts do not measure an improvement in the agent. The shared business checks show that B002 delivered more requested facts and that B001's follow-up gap persisted.

## Priorities for the next iteration

1. **Preserve verified policy and missing-data answers in fallback.** Include applicable runbook conditions, the requested scope, and explicit uncertainty when supported.
2. **Make same-window follow-ups reliable.** Verify evidence reuse or refresh and render derived facts such as successful transaction counts.
3. **Tie recommendations and conclusions to the question and evidence.** Avoid unsolicited monitoring advice and explicitly answer escalation and root-cause questions within the limits of the available evidence.
