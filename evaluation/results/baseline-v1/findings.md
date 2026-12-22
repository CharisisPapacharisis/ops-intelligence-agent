# Basic ADK development baseline findings

The native ADK baseline evaluated all **16 development cases**. Three passed and 13 failed. There were zero execution errors and zero unevaluated cases. Average trajectory score was **0.9063** and average response match was **0.4007**.

The [structured summary](summary.json) and [case results](case_results.csv) preserve the expected and actual tool calls, responses, and captured grounding diagnostics. This run used tool trajectory and response overlap. The original-to-optimized comparison uses two runs under the same advanced scoring criteria. [Advanced comparison](../final_summary.md#agent-optimization)

## Failed cases

**T** is the tool trajectory score, with a threshold of **1.0**. **R** is the response match score, with a threshold of **0.6**. The classification describes the primary finding from comparing the actual answer with the case requirements.

| Case | Failed criterion | Primary finding | Future improvement |
|---|---|---|---|
| S002 | R .469 | **Response similarity limitation.** The correct 30-minute Western Europe bank-transfer query returned 23 transactions and zero failures. The answer reported both with the correct window. | Score counts and time boundaries directly. |
| S003 | R .553 | **Response similarity limitation.** The correct hourly Southern Europe wallet query supported 114.3 ms average latency versus 113.0 ms baseline. The answer reported both. | Score latency values and units directly. |
| S005 | R .564 | **Semantic reasoning error.** The historical query and metrics were correct. The unsolicited recommendation to continue monitoring was inappropriate given 22.39% failures and latency at 3.47× baseline. | Assess recommendations separately from factual accuracy. |
| S007 | R .554 | **Grounding validator issue.** Prediction and RB-002 calls matched. Fallback retained the verified 0.9902 score, served version, and horizon but omitted the requested interpretation after `invalid_policy_assessment`. | Preserve verified policy guidance when a submitted assessment fails. |
| S008 | R .035 | **Grounding validator issue.** RB-001 was retrieved successfully. The draft had an unexpected structure, and fallback omitted the P2 conditions. | Give policy-only answers a verified fallback. |
| S009 | R .095 | **Grounding validator issue.** RB-003 was retrieved successfully. The policy assessment failed validation, and fallback omitted the approval requirements. | Preserve verified authorization requirements in fallback. |
| S010 | R .561 | **Grounding validator issue.** Required calls matched, with an extra RB-003 lookup. Fallback preserved metrics and prediction but omitted the policy assessment and P2 recommendation. | Score the policy decision separately from the evidence display. |
| S011 | R .260 | **Grounding validator issue.** The historical query and RB-001 matched, with an extra unavailable prediction. The malformed answer fell back to two rates and omitted the qualifying volume, sustained windows, and P2 conclusion. | Preserve the evidence needed to explain escalation eligibility. |
| B001 | T .500, R .265 | **Grounding validator issue.** The first turn matched. The follow-up made no query, an acceptable reuse path in companion metadata but not in native scoring. Grounding rejected the cited ID and the final answer omitted the 55 successful transactions. | Check reuse or refresh of the same window and score the derived count. |
| B002 | R .418 | **Grounding validator issue.** Both queries matched, including the new Western Europe wallet scope and explicit timestamp. Both drafts were malformed. Fallback reported the correct rates but omitted counts and latency. | Check completeness across turns, especially after scope changes. |
| B003 | R .405 | **Response similarity limitation.** The correct query supported the verified 20.29% answer, which implicitly corrected the proposed 25%. The reference also included counts and latency the prompt had not requested. | Score the premise correction and verified rate directly. |
| B004 | T .000, R .271 | **Grounding validator issue with extra calls.** Native scoring penalized the omitted `lookback_minutes` argument even though its default is 60. The agent also fetched three runbooks and a prediction. Fallback omitted the conclusion that the outage was unverified. | Normalize default arguments, flag extra calls, and check the statement of root-cause uncertainty. |
| B005 | R .056 | **Grounding validator issue.** BigQuery returned insufficient data, and an extra prediction was unavailable. The malformed draft led to a generic fallback that omitted the requested window and which metrics were unavailable. The answer fabricated no values. | Render a scoped unavailable-data message from the tool result. |

Fallback occurred in 10 of 16 cases, including S004, which passed native scoring. The saved diagnostics show which checks rejected a draft. The original rejected drafts were unavailable, so the exact defect behind each `invalid_policy_assessment` remains unknown.

## Priorities for the next evaluation iteration

1. **Score business outcomes directly.** Check numerical values, units, scope, decision criteria, and whether the answer addresses the question. Keep text overlap as a diagnostic.
2. **Preserve answerable content in fallback.** Test that verified policy facts, scoped missing-data messages, and explicit uncertainty reach the final answer.
3. **Evaluate effective tool behaviour across turns.** Accept same-window reuse or refresh where appropriate, treat omitted defaults as equivalent to explicit defaults, and track unnecessary calls separately.
