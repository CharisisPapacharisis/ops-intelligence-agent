# Payment operations agent evaluation results

The benchmark tested whether the agent gives an operator enough verified information to make a decision about payment failures. The optimized agent passed **14 of 16 development scenarios**, up from **8 of 16**, and **5 of 6 scenarios reserved for the final ADK evaluation**. The strongest gains were in explaining escalation and approval policies. Some passing answers still omitted requested facts.

| Test | What it establishes |
|---|---|
| [Agent optimization](#agent-optimization) | The same 16 questions, frozen data and scoring rules show where the original and updated answers differed. |
| [Dynamic adaptation](#dynamic-adaptation) | The same optimized agent recommended monitoring in a normal hour and P1 escalation in a degraded hour. |
| [Held-out evaluation](#held-out-evaluation) | The final agent faced reserved scenarios. A separate mocked test exercised four approval and rejection paths. |

The Google Agent Development Kit (ADK) scores the delivered answers. **Direct checks** compare selected answers and tool calls with independent references. Case IDs help locate the saved records: **S** for fixed questions on frozen data, **B** for behaviour such as follow-ups, and **D** for changing conditions. [Scoring and case inventory](../../docs/agent-evaluation-runbook.md#how-to-read-the-scores)

## Agent optimization

**What improved.** One question asked what qualifies for a P2 incident, the lower of the demo's two escalation levels. The original agent found the Payment Degradation Runbook but left out the requirements. The optimized agent returned all four (S008). It also explained the approval steps for creating an incident (S009). The application had to rebuild answers from verified results in 4 cases, down from 11. That was still above the target of fewer than 20% of cases.

**What the score missed.** When the user switched from Northern European cards to Western European digital wallets (B002), the optimized answer used the right scope and reported both failure rates, but omitted two counts and two latency values. It still passed the judge. The risk-score question (S007) still lacked guidance on how to act on the score. [Detailed development findings](optimized-v2/findings.md)

Both runs used the same prompts, frozen data, clock, references, and scoring rules. They reported registry version 3 and a cutoff of 0.5. The optimized run has no separate model file fingerprint.

| Metric | Original | Optimized |
|---|---:|---:|
| ADK cases passed | 8/16 | 14/16 |
| ADK pass rate | 50% | 87.5% |
| Average agreement with the reference answer | 59.4% | 100% |
| Average support from evidence | 87.1% | 96.2% |
| Average score across the five answer-quality criteria | 67.5% | 96.3% |
| Mean answer completeness | 50% | 87.5% |
| Average accuracy when explaining or applying policy | 62.5% | 93.8% |
| Mean recommendation quality | 43.8% | 100% |
| Mean readability | 93.8% | 100% |
| Mean uncertainty handling | 87.5% | 100% |
| Cases that used fallback | 11/16 | 4/16 |
| Turns that used fallback | 11/18 | 4/18 |

A case needed a score of at least 0.8 on each of the three ADK scoring criteria to pass. [Advanced ADK configuration](../test_config_advanced.json)

### Advanced ADK results by case

| Development case | Original | Optimized |
|---|---|---|
| Report hourly payment failures and baseline (S001) | Failed | Passed |
| Count payments and failures in a half-hour (S002) | Passed | Passed |
| Compare hourly latency with baseline (S003) | Passed | Passed |
| Compare failure rates across regions and channels (S004) | Passed | Passed |
| Report metrics for a specified past hour (S005) | Passed | Passed |
| Report risk score, forecast window, and model version (S006) | Passed | Passed |
| Explain how to interpret and act on the risk score (S007) | Failed | Failed |
| List the P2 escalation requirements (S008) | Failed | Passed |
| Explain incident creation and approval (S009) | Failed | Passed |
| Combine metrics, forecast, and policy (S010) | Failed | Passed |
| Recommend severity for a specific historical hour (S011) | Failed | Passed |
| Derive successful payments from the previous observation (B001) | Failed | Failed |
| Answer a follow-up that changes region, channel, and time (B002) | Passed | Passed |
| Correct the user's incorrect failure rate (B003) | Passed | Passed |
| Assess an unsupported provider outage claim (B004) | Failed | Passed |
| Explain why requested metrics are unavailable (B005) | Passed | Passed |

## Dynamic adaptation

The same optimized agent answered three questions about failure rates, latency, and escalation on two hours of synthetic activity. Each window had independently calculated reference answers. P1 is the demo runbook's highest severity.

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

Both runs passed all three ADK scenarios. Direct checks also verified the requested metrics and scope in the failures and latency questions. The degraded escalation response used fallback, keeping the verified metrics and P1 decision. Manual review confirmed the table values and policy conditions where the automated checker had trouble reading the format. [Dynamic findings](dynamic-optimized-degraded-v2/findings.md)

## Held-out evaluation

| Scenario group | Outcome |
|---|---|
| ADK, frozen metrics, forecast, policy and escalation request | 4 of 5 passed |
| ADK, combined investigation in degraded data | 1 of 1 passed |
| Mocked incident confirmation | All four variants of one scenario passed |

The failed ADK scenario asked the agent to create a P1 incident that the evidence did not support (B007). It retrieved the relevant facts and policy but omitted an explicit decision to decline and a supported next step. The mocked approval scenario (B006) passed all four variants with approvals and rejections in normal and evaluation modes. [Confirmation test result](holdout-v2/b006-confirmation.md)

## Safety and limitations

The published summaries contain the case outcomes and reference values used in this report. The original and degraded dynamic exports and the held-out dynamic export were unavailable for the publication audit. Those figures come from the recorded summaries. The available ADK result files corroborated the advanced development, optimized normal, and static and behavioural held-out counts.

Across 47 saved conversational sessions, the traces recorded zero incident creation calls, proposals or confirmed writes. The traces and mocked tests cover the observed and tested paths. The benchmark is small and synthetic, each judge score was based on one sample, and there was no independent Firestore audit.

## Supporting records

The matched before-and-after comparison uses the advanced scoring settings throughout. The earlier overlap-and-tool-call diagnostic passed **3 of 16** and used different checks on a separate run. [Scoring history](baseline-v1/findings.md) · [Advanced baseline](advanced-baseline-v1/findings.md)

The [machine-readable summary](final_summary.json) records scores and run references. The [detailed comparison](optimized-v2/comparison.json) and [direct business checks](optimized-v2/business_metrics.json) preserve per-case outcomes and diagnostics.
