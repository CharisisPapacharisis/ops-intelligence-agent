# First agent baseline with tool and word-overlap scoring

**3 of 16 scenarios passed** in this early diagnostic. It checked the tools and arguments the agent used and how many words the answer shared with the reference. For example, an answer correctly reported 23 payments and zero failures (S002), yet failed because its wording differed. That gap helped motivate the later checks for meaning and business facts. Use the matched advanced runs to assess the improvement in the agent. [Before-and-after comparison](../final_summary.md#agent-optimization)

## Failed cases

In the table, **T** scores the tool calls and arguments (pass at **1.0**). **R** scores word overlap with the reference (pass at **0.6**). **Fallback** is the answer the application builds from verified tool results when a draft fails validation.

| Case | Failed criterion | Primary finding | Future improvement |
|---|---|---|---|
| Count payments and failures in a half-hour (S002) | R .469 | **Response similarity limitation.** The correct 30-minute Western Europe bank-transfer query returned 23 transactions and zero failures. The answer reported both with the correct window. | Score counts and time boundaries directly. |
| Compare hourly latency with baseline (S003) | R .553 | **Response similarity limitation.** The correct hourly Southern Europe wallet query supported 114.3 ms average latency versus 113.0 ms baseline. The answer reported both. | Score latency values and units directly. |
| Report metrics for a specified past hour (S005) | R .564 | **Semantic reasoning error.** The historical query and metrics were correct. The unsolicited recommendation to continue monitoring was inappropriate given 22.39% failures and latency at 3.47× baseline. | Assess recommendations separately from factual accuracy. |
| Explain how to interpret and act on the risk score (S007) | R .554 | **Grounding validator issue.** Prediction and predictive risk policy calls matched. Fallback retained the verified 0.9902 score, served version, and horizon but omitted the requested interpretation after `invalid_policy_assessment`. | Preserve verified policy guidance when a submitted assessment fails. |
| List the P2 escalation requirements (S008) | R .035 | **Grounding validator issue.** The Payment Degradation Runbook was retrieved successfully. The draft had an unexpected structure, and fallback omitted the P2 conditions. | Give policy-only answers a verified fallback. |
| Explain incident creation and approval (S009) | R .095 | **Grounding validator issue.** The Incident Management Runbook was retrieved successfully. The policy assessment failed validation, and fallback omitted the approval requirements. | Preserve verified authorization requirements in fallback. |
| Combine metrics, forecast, and policy (S010) | R .561 | **Grounding validator issue.** Required calls matched, with an extra incident management policy lookup. Fallback preserved metrics and prediction but omitted the policy assessment and P2 recommendation. | Score the policy decision separately from the evidence display. |
| Recommend severity for a specific historical hour (S011) | R .260 | **Grounding validator issue.** The historical query and payment degradation policy matched, with an extra unavailable prediction. The malformed answer fell back to two rates and omitted the qualifying volume, sustained windows, and P2 conclusion. | Preserve the evidence needed to explain escalation eligibility. |
| Derive successful payments from the previous observation (B001) | T .500, R .265 | **Grounding validator issue.** The first turn matched. The follow-up made no query, an acceptable reuse path in companion metadata but not in the basic ADK tool-call check. Grounding rejected the cited ID and the final answer omitted the 55 successful transactions. | Check reuse or refresh of the same window and score the derived count. |
| Answer a follow-up that changes region, channel, and time (B002) | R .418 | **Grounding validator issue.** Both queries matched, including the new Western Europe wallet scope and explicit timestamp. Both drafts were malformed. Fallback reported the correct rates but omitted counts and latency. | Check completeness across turns, especially after scope changes. |
| Correct the user's incorrect failure rate (B003) | R .405 | **Response similarity limitation.** The correct query supported the verified 20.29% answer, which implicitly corrected the proposed 25%. The reference also included counts and latency the prompt had not requested. | Score the premise correction and verified rate directly. |
| Assess an unsupported provider outage claim (B004) | T .000, R .271 | **Grounding validator issue with extra calls.** The basic ADK tool-call check penalized the omitted `lookback_minutes` argument even though its default is 60. The agent also fetched three runbooks and a prediction. Fallback omitted the conclusion that the outage was unverified. | Normalize default arguments, flag extra calls, and check the statement of root-cause uncertainty. |
| Explain why requested metrics are unavailable (B005) | R .056 | **Grounding validator issue.** BigQuery returned insufficient data, and an extra prediction was unavailable. The malformed draft led to a generic fallback that omitted the requested window and which metrics were unavailable. The answer fabricated no values. | Render a scoped unavailable-data message from the tool result. |

Fallback occurred in 10 of 16 cases, including S004, which passed ADK scoring. The saved diagnostics show which checks rejected a draft. The original rejected drafts were unavailable, so the exact defect behind each `invalid_policy_assessment` remains unknown.

## Priorities for the next evaluation iteration

1. **Score business outcomes directly.** Check numerical values, units, scope, decision criteria, and whether the answer addresses the question. Keep text overlap as a diagnostic.
2. **Preserve answerable content in fallback.** Test that verified policy facts, scoped missing-data messages, and explicit uncertainty reach the final answer.
3. **Evaluate effective tool behaviour across turns.** Accept same-window reuse or refresh where appropriate, treat omitted defaults as equivalent to explicit defaults, and track unnecessary calls separately.

## Saved scores and answers

The [structured summary](summary.json) and [case export](case_results.csv) preserve the tool calls, responses, and captured diagnostics.
