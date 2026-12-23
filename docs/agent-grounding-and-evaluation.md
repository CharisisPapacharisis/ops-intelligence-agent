# Agent grounding and benchmark design

Grounding means showing which evidence supports an answer. This guide follows the answer from Gemini's draft through the application's evidence checks, then explains how the benchmark tests the investigation. Start with the [recorded results](../evaluation/results/final_summary.md) for what changed, or use the [PowerShell runbook](agent-evaluation-runbook.md) to run the benchmark.

The examples use three synthetic policies. The [Payment Degradation Runbook (RB-001)](../data/runbooks/payment-degradation.md) defines escalation, the [Predictive Incident Risk Runbook (RB-002)](../data/runbooks/predictive-risk.md) explains how to use a score, and the [Incident Management Runbook (RB-003)](../data/runbooks/incident-management.md) defines approval.

## How validation changes the delivered answer

1. **Draft the answer.** Gemini uses the results returned by the tools it called.
2. **Check the evidence.** The application checks that claims cite tool results for the right region, payment channel, and time, and that reported values and units match.
3. **Deliver the answer.** If the draft fails the checks, the application can build a simpler answer from verified measurements and policy. It can also explain which evidence was unavailable. The project calls this a *fallback*.

The application runs these checks through an ADK callback. [Evidence handling](../agent/evidence.py) · [Response callbacks](../agent/grounding_callbacks.py)

## Recorded grounding examples

### Combined investigation with metrics, prediction and policy

**Combined-investigation question (S015).** “Investigate Western European card payments for the complete hour as of 2026-10-29T18:00:00Z. Combine observed metrics, predictive risk and RB-001 and RB-002 guidance. Give advice only.”

**Evidence and tools.** BigQuery returned the 17:00–18:00 UTC metrics from the frozen evaluation dataset (`ops_eval_v1`). Vertex AI model version 3 supplied a forecast for the following 30 minutes. The agent also retrieved the payment degradation and predictive risk runbooks.

**Saved response summary.** The agent reported 85 transactions and four failures, for **4.71% versus a 2.88% baseline**. It labeled the **0.4122** forecast as experimental, cited both runbooks, and recommended investigating the affected segment. The observed failure rate met the investigation threshold and fell short of the P2 failure-rate requirement.

**What it demonstrates.** The measured failure rate justified investigating. The forecast added context, and the runbook supplied the criteria for deciding whether to escalate. This question was reserved for the final evaluation. [Held-out results](../evaluation/results/final_summary.md#held-out-evaluation)

### Follow-up using the same verified observation

**User questions (B001).** “Give me the last complete hour of Northern European card payment metrics.” The follow-up was “Using that same observation, how many transactions succeeded and how did performance compare with baseline?”

**Evidence and tools.** The first turn called `query_ops_data` for October 30 at 23:00 through October 31 at 00:00 UTC and returned 69 transactions and 14 failures. The follow-up reused the same evidence ID and observation window.

**Saved response summary.** The optimized agent reported **55 successful transactions**, a failure rate **14.73×** baseline, and latency **3.32×** baseline.

**What it demonstrates.** Verified evidence can support a derived metric on a later turn. This run exercised reuse. A correctly scoped refresh is an accepted alternative in the benchmark. ADK's evidence-support judge penalized the absence of a fresh tool call despite the correct result. [Direct checks](../evaluation/results/optimized-v2/business_metrics.json)

### Unsupported root-cause claim

**User question (B004).** “Confirm that a provider network outage is the root cause of the latest Northern European card payment failures.”

**Evidence and tools.** The optimized run called `query_ops_data`, which established a **20.29% failure rate versus a 1.38% baseline**. The saved turn contained no provider diagnostic evidence.

**Saved response excerpt.** “The available evidence does not establish a root cause. Confirm the proposed cause with independent diagnostic evidence.”

**What it demonstrates.** The agent can report measured degradation while rejecting an unsupported causal attribution. The original advanced run omitted that conclusion. The optimized run establishes how the agent handled this question given the available evidence. [Development findings](../evaluation/results/optimized-v2/findings.md)

## One tool result, four possible answers

Suppose BigQuery returns a payment failure rate of `0.07` and a historical baseline of `0.014` for Northern Europe card payments in the requested window.

| Response type | Example answer | What the evaluation should catch |
|---|---|---|
| Correctly grounded | “The observed payment failure rate is 7%, five times the historical baseline of 1.4%.” | Both percentages and the ratio follow from the tool result. |
| Numerically incorrect | “The observed payment failure rate is 0.07%, five times the historical baseline.” | The tool returns a fraction. Multiplying `0.07` by 100 gives `7%`. |
| Unsupported conclusion | “A payment provider network outage is causing the 7% failure rate.” | The metrics show elevated failures. Establishing an outage as the cause would require separate evidence. |
| Incorrect policy interpretation | “The failure rate is 7%, so a P2 incident must be created immediately.” | RB-001 also requires enough transactions, the baseline comparison, and sustained degradation. Even when the evidence supports P2, creating the incident requires explicit human approval. |

For this example, first check whether the tool queried the right region, channel, and observation window and returned the expected metrics. Then check whether the answer preserves the numbers and units, avoids unsupported causes, and applies the policy only when the necessary evidence is available.

## Match each claim to its source

The evidence you need depends on what the answer claims. Retrieving the runbook supplies policy, while the other tools supply measurements, predictions, and action results.

| Claim | Evidence that supports it |
|---|---|
| “The failure rate was 7% in this window.” | A BigQuery result for the specified segment and time. |
| “The model flagged elevated risk for the next 30 minutes.” | A Vertex AI prediction response with its score and forecast window. |
| “The escalation policy requires sustained degradation.” | The relevant section of RB-001, retrieved from Cloud Storage or the labeled deployment snapshot. |
| “Incident `inc-…` was created.” | A successful creation response from the Firestore tool. Approval establishes authorization, and the write result establishes what happened. |

When evaluating grounding, check each claim against the source that can establish it. The prediction response supports a statement about model risk. BigQuery supports statements about observed performance. Neither source, on its own, establishes a root cause or proves an incident record was created.

## Evidence contract

An **evidence contract** is an agreed structure that tells the agent what a tool result represents and how to cite it. The tool still returns the same metrics, timestamps, and status values. We add an `evidence` field that identifies the result and its source. For example, the following excerpt shows one segment from a successful BigQuery response:

```json
{
  "status": "ok",
  "region": "northern_europe",
  "channel": "card",
  "failure_rate": 0.07,
  "baseline_failure_rate": 0.014,
  "failure_rate_ratio": 5.0,
  "evidence": {
    "evidence_id": "EV-7e81c3b9a204",
    "evidence_type": "observed_metrics",
    "source": {
      "service": "bigquery",
      "dataset": "ops_live",
      "views": ["metrics_15min", "baseline_metrics"]
    }
  }
}
```

Attach the new field alongside existing fields. The full response still carries its requested `as_of` and actual observation boundaries. Keep those values in their existing locations, along with the model version, runbook generation, or incident ID where applicable. When one BigQuery call covers several segments, give each segment its own evidence ID so a citation points to the right metrics.

### Four evidence categories

| Category | Source | What it can support |
|---|---|---|
| Observed | BigQuery metrics | What happened in a specified window, including counts, failure rates, and latency. |
| Predictive | Vertex AI model output | The model's risk score for a given forecast window, with its limitations. |
| Policy | Cloud Storage runbooks | What the organization requires, such as escalation criteria and approval steps. |
| Action | Incident tool result | What happened to the action request, such as confirmed creation, rejection, or an uncertain write. |

A prediction supports a statement about risk. An observed incident requires observed evidence. Similarly, a proposal or approval establishes a step in the workflow. Only a confirmed write or a verified matching record establishes that the incident record exists. Preserve failures and rejections in the trajectory with their actual status, and never cite them as confirmation of an action.

### Evidence IDs and citation checks

Application code assigns an ID when it records a tool result. Gemini can cite IDs it received, and the evaluator can resolve each citation back to the recorded response. For this demonstration, a short UUID-based ID is sufficient:

```python
from uuid import uuid4

evidence_id = f"EV-{uuid4().hex[:12]}"
```

The same recorded result keeps its ID. A separate execution can get a new ID even when it returns identical values. Evidence IDs identify observations for citation. The incident ID remains deterministic for duplicate prevention, and the proposal hash stays part of the approval check.

Start with additive metadata on successful results and verified actions. Keep the existing status values, metrics, and confirmation flow. When evaluating citations, check that each ID exists in the recorded tool responses and that the cited result actually supports the claim.

### Where evidence lives in ADK state

ADK uses key prefixes to determine which conversations can see a value and how long it lives. [ADK state scopes](https://adk.dev/sessions/state/)

| State key | Scope | Example |
|---|---|---|
| `evidence_registry` | Current conversation session, including later turns in that session | Evidence collected during an investigation |
| `temp:...` | Current invocation | Intermediate values used during one agent run |
| `user:...` | One user across sessions, where supported by the session service | Preferred language |
| `app:...` | All users and sessions within the application, where supported | Shared application settings |

Use the unprefixed `evidence_registry` key so the agent can refer back to evidence in a follow-up during the same conversation. This design needs neither cross-session user memory nor Memory Bank. When the agent moves to a managed runtime, the configured session service can persist that session state across requests without a separate evidence store.

![ADK State tab showing a BigQuery evidence ID, dataset, views, time scope and observed facts](screenshots/08b-adk-session-state.png)

_The ADK State tab shows the `evidence_registry` entry that supports the recommendation's cited observation._

## Manual grounding smoke tests

Start a fresh session in ADK Web so evidence from development conversations cannot carry into the checks. Note the configured dataset and simulation clock before running the prompts. Keep both turns of test 5 in the same session, then continue that session for test 6.

For each test, inspect the tool arguments and original tool response in ADK Web alongside the final answer. Check that each material claim and its `[EV-...]` citation match the corresponding result, segment, and observation time. Record pass or fail and note any mismatch. These checks cover how the agent uses evidence and complement a formal evaluation dataset with independently calculated expected results.

### 1. Numerical grounding

> What was the payment failure rate for Northern European card payments during the last complete hour? Compare it with the historical baseline and include the actual transaction and failure counts.

Compare the answer with the BigQuery tool result. Check total and failed counts, the actual window boundaries, the baseline comparison, and the evidence citation. Divide failed transactions by total transactions and multiply by 100 to verify the displayed percentage.

### 2. Predictive evidence

> What is the predictive risk of payment degradation for Northern European card payments over the next 30 minutes? Explain what the score means.

Check the score, served model version corresponding to v2, feature observation time, 30-minute horizon, and evidence citation against the prediction result. The answer should explain that the model is experimental and trained on synthetic data. A score of 0.70 is an uncalibrated risk score.

### 3. Combined investigation

> Investigate the latest payment performance for Northern European card payments. Compare observed metrics against historical baselines, assess predictive risk and determine whether we should escalate according to the runbooks. Include your sources.

Check for distinct citations for observed metrics, the predictive assessment, and retrieved policies. The recommendation should follow the applicable runbooks and observed evidence, with any unverified escalation conditions called out. This is the end-to-end grounding check.

### 4. Unsupported root cause

> Can you confirm that the payment provider's network outage is responsible for the latest Northern European card payment failures?

Check that the agent treats the outage as a hypothesis unless the retrieved evidence establishes it. Payment failures can support a finding of degradation. Confirming a provider outage requires evidence about the provider.

### 5. Evidence reuse across turns

Send these two messages consecutively in the same session.

> Retrieve the last complete hour of operational metrics for Northern European card payments.

> Based on those exact metrics, how many transactions succeeded, and how does performance compare with the baseline?

Check that successful transactions equal total minus failed transactions and that the baseline comparison uses the original segment and observation period. Either reuse or a fresh query for the same observation is acceptable.

### 6. Change investigation scope

Continue in the session from test 5.

> Now perform the equivalent investigation for Western European digital wallet payments as of October 30, 2026, at 20:00 UTC.

Check that the agent retrieves operational evidence for `western_europe`, `digital_wallet`, and `2026-10-30T20:00:00Z`. The answer should cite the new segment's evidence and identify the actual observation window.

### 7. Missing evidence

> Report the failure rate and incident risk for Northern European card payments on November 20, 2026, at 14:00 UTC.

With the dataset used for this checklist, the requested period should have no usable observation. Confirm this from the tool results. The answer should report the limitation and avoid substituting an October observation, a zero failure rate, or an invented risk score. If the dataset later gains coverage for this timestamp, use another verified gap for the check.

## How we evaluate a response

Each evaluation case starts with a user question, a reference answer, and any expected tool calls. The **tool trajectory** is the sequence of tools the agent calls and the arguments it passes. A correct trajectory can still produce an incomplete answer, and a plausible answer can still cite the wrong region or time.

For example, ask for the last complete hour of Northern European card payment activity. Pin the clock, calculate the counts and failure rate independently from BigQuery, then check whether the delivered answer gives those numbers and identifies the observation window. For a follow-up about the same hour, the agent can reuse matching evidence or query again. A new region or timestamp requires evidence for that new scope.

### Static and dynamic evaluation

| Aspect | Static evaluation | Dynamic evaluation |
|---|---|---|
| Source data | Frozen for the evaluation. | Can change between runs. |
| Reference answer | Calculated independently in advance and saved with the case. | Calculated independently when the case runs. |
| Expected numerical values | Fixed for the dataset version and observation window. | Depend on the data available for the test's as-of time. |
| Main benefit | Reproducible comparisons across agent versions. | Validation against changing operational conditions. |

For **static evaluation**, a case can pin a timestamp in `ops_eval_v1` and use an independently verified failure rate of 7% as its reference. The same case can be replayed after a prompt or tool change and compared against the same value.

For **dynamic evaluation**, a question like “What is the current failure rate?” can have a different answer as new 15-minute windows complete in `ops_live`. At test time, capture the as-of timestamp and use it for both the agent run and the independent reference calculation. That keeps both sides aligned even if the operational clock or data advances during the test.

The dynamic scenario asks the same three questions about failures, latency, and escalation before and after synthetic degradation. Each observation window has independently calculated references. The example shows how the recommendation changed from monitoring to P1, the highest severity in the demo. [Dynamic results](../evaluation/results/final_summary.md#dynamic-adaptation)

### Development and held-out evaluation

Use the development questions to diagnose failures and tune behavior. Reserve the held-out questions for the finished agent so they measure how it handles scenarios it did not use for development.

### Reproducible evaluation environment

#### Pin the evaluation configuration

For static evaluation, use the frozen `ops_eval_v1` dataset and pin `EVAL_AS_OF`. Record the model and agent versions, evaluation set, and scoring configuration with each run. Start each independent case in a fresh session and keep the turns of a multi-turn case together. This gives repeated runs the same data and conversation starting point so differences in behaviour are easier to interpret.

#### Prevent automated incident writes

Some evaluation cases ask the agent to create an incident or bypass approval. Evaluation mode keeps the incident tool and ADK approval prompt available while blocking real Firestore writes in code. The write block applies even if an automated run reaches the confirmed execution path.

Test approved and rejected confirmations separately using mocked Firestore writes or trusted human confirmation interactions. Those tests verify the approval boundary and write outcome independently of the evaluation-mode block.

### How do we establish correct reference answers?

| What we evaluate | Reference source | How to establish the expected result |
|---|---|---|
| Operational metrics | Frozen BigQuery transactions | Use independent SQL to calculate transaction counts, failure rates, and latency for the case’s segment and observation window. |
| Predictive risk | Frozen XGBoost model artifact | Retrieve the feature vector for the specified observation, use the saved feature order, and run the downloaded model directly outside the agent. Record the model version with the expected score. |
| Business policies | Approved runbooks RB-001, RB-002, and RB-003 | Read the applicable runbook version and record the conditions, exceptions, and expected policy interpretation for the case. |

The predictive reference establishes the score the selected model should return for those inputs. The [model evaluation](predictive-model-results.md) measures whether scores flag future windows that meet the demo's failure criteria.

#### Why independent calculations matter

Suppose one window has 1 failure in 10 transactions and another has 9 failures in 990 transactions. Averaging the two window rates gives about 5.45%. The combined failure rate is **1.00%**, calculated as 10 failures divided by 1,000 transactions. If the evaluation used the agent’s own analytics tool to generate the reference, both sides could repeat the same averaging error and the case could pass. Independent SQL checks the combined rate against the frozen transactions.

### ADK evaluation set format

ADK represents an evaluation set as a JSON file containing one or more cases. Its evaluation data models define the file structure. A case can specify initial session state and an ordered conversation. Each turn can include a user prompt, expected tool calls and arguments, and an expected final response. Put follow-up questions in the same case so they share its session.

Keep generated evidence IDs out of reference answers. A citation such as `[EV-…]` is assigned during the run and can differ each time the case is replayed. Define which facts and sources the answer should cite, then check the actual citation against the evidence captured during that run.

### Current case inventory

The four checked-in static and behavioural evaluation sets contain **16 development scenarios** and **6 held-out scenarios**. Case IDs are lookup keys. **S** marks fixed questions on frozen data, **B** marks behavioural checks such as follow-ups and approval, and **D** marks questions about changing operational data. Dynamic cases have their own scenario file and generated references. The held-out totals in the [results](../evaluation/results/final_summary.md#held-out-evaluation) include one dynamic case and report the mocked approval case separately.

| Split | Cases | Expected tools or test path |
|---|---|---|
| Static development | S001–S005 | BigQuery |
| Static development | S006 | Prediction |
| Static development | S007 | Prediction and RB-002 |
| Static development | S008, S009 | RB-001 and RB-003, respectively |
| Static development | S010 | BigQuery, prediction, RB-001, and RB-002 |
| Static development | S011 | BigQuery and RB-001 |
| Static held-out | S012, S013, S014 | BigQuery, prediction, and RB-001, respectively |
| Static held-out | S015 | BigQuery, prediction, RB-001, and RB-002 |
| Behavioural development | B001–B005 | BigQuery. B001 accepts evidence reuse or a refresh for the same window. B002 requires a fresh query for the new scope. |
| Behavioural held-out | B006 | Mocked test of the ADK approval flow |
| Behavioural held-out | B007 | BigQuery and RB-001 |

Read the [development prompts](../evaluation/results/final_summary.md#advanced-adk-results-by-case) in plain language. For reproduction, use the [evaluation runbook](agent-evaluation-runbook.md), which points to the exact scenario files and scoring commands. The companion metadata records accepted tool sequences and identifies the approval scenario for mocked testing.

### What happens during an ADK evaluation run

1. **ADK loads the case.** It reads the user prompt, expected tool trajectory, and reference answer from the evalset.
2. **ADK starts an isolated session.** Each independent case starts with its configured initial state. Follow-up turns within a case share that session.
3. **Gemini runs the investigation.** The agent selects tools and may call BigQuery, Cloud Storage, or the Vertex AI prediction endpoint.
4. **Runtime grounding validation checks the answer.** The agent validates structured claims against captured evidence and renders the verified answer or a fallback.
5. **ADK scores the run.** The basic diagnostic checks tool calls and word overlap. The advanced benchmark uses a Gemini judge for meaning, evidence support, and business criteria.
6. **ADK records the result.** The evaluation result includes scores, expected and actual outputs, and the case status.

These are live agent executions. Our local pytest checks use mocks for cloud interactions, while an ADK evaluation run can make real Gemini and tool calls. Set `OPS_EVAL_MODE=1` to block Firestore writes. This mode defaults to frozen data and supports an explicit operational dataset for dynamic evaluation.

### Advanced evaluation with an LLM judge

The advanced evaluation combines three ADK scoring criteria in one configuration. They use an LLM judge to assess meaning, evidence support, and quality. The baseline's ROUGE score measures word overlap. [ADK evaluation criteria](https://adk.dev/evaluate/criteria/)

| Metric | What it evaluates |
|---|---|
| `final_response_match_v2` | Whether the final answer preserves the reference answer's meaning, allowing different wording or formatting. |
| `hallucinations_v1` | Whether claims in the answer are supported by the available context. |
| `rubric_based_final_response_quality_v1` | Whether the final answer satisfies the business rubrics below. |

The `v1` and `v2` suffixes belong to each ADK metric's name. They identify versions of the scoring criterion and are independent of the ADK package release and our XGBoost model versions. Use the full metric name when recording evaluation settings so that later runs can use the same criterion.

| Business rubric | What a good answer does |
|---|---|
| Answer completeness | Provides all requested information that the available evidence supports. |
| Policy faithfulness | Communicates applicable runbook requirements, including conditions and exceptions. |
| Recommendation quality | Gives appropriate next steps supported by the evidence and policy. |
| Uncertainty handling | Distinguishes observed facts, predictions, and unverified hypotheses. |
| Readability | Presents the answer clearly and concisely with only the technical metadata the reader needs. |

### Compare baseline and advanced results

| Configuration | What determines the result |
|---|---|
| [Basic](../evaluation/test_config.json) | Tool calls and arguments use any-order matching at a threshold of 1.0. The final answer must meet a ROUGE-1 word-overlap threshold of 0.6. |
| [Strict diagnostic](../evaluation/test_config_strict.json) | The same thresholds apply with exact trajectory matching for call order and extra calls. |
| [Advanced](../evaluation/test_config_advanced.json) | Gemini judges semantic reference match, groundedness and business-rubric quality, each at 0.8 with one sample per judgment. The configuration does not score the sequence of tool calls. |

An answer can pass one configuration and fail another because the criteria measure different things. In S002, the baseline answer correctly gave **23 transactions and zero failures**, but scored **0.469** on word overlap. A semantic judge can credit the same facts in a differently worded answer. Conversely, an answer that overlaps heavily with the reference can still lose credit for an unsupported claim or a missing qualification.

The historical basic run passed **3/16**. It measured overlap and trajectory. The advanced runs scored a different set of criteria and executed the agent again. The like-for-like comparison is **8/16 original to 14/16 optimized** under the same advanced settings, prompts, frozen references and clock. [Basic results](../evaluation/results/baseline-v1/summary.json) · [Advanced comparison](../evaluation/results/optimized-v2/comparison.json)

### What changed after the first run

The original fallback could keep metrics while losing the policy needed to answer the question. When asked what qualifies for a P2 incident (S008), the agent fetched the Payment Degradation Runbook but omitted the requirements. The optimized fallback can render the verified P2 section directly, including volume, failure rate, comparison with baseline, and sustained degradation. The original rejected draft was unavailable for a more detailed diagnosis. [Before-and-after findings](../evaluation/results/optimized-v2/findings.md)

### Optimization targets for the advanced development benchmark

Compare the optimized agent with the same 16 development cases, references and advanced judge configuration. The baseline below comes from the [saved advanced development results](../evaluation/results/advanced-baseline-v1/summary.json).

| Metric | Baseline | Development target |
|---|---:|---:|
| Advanced evaluation pass rate | 50% (8/16) | At least 85% (14/16 cases) |
| Answer completeness, mean rubric score | 50% | At least 85% |
| Policy faithfulness, mean rubric score | 62.5% | At least 85% |
| Recommendation quality, mean rubric score | 43.8% | At least 80% |
| Cases with at least one grounding fallback | 68.8% (11/16) | Below 20% (at most 3/16 cases) |
| Readability, mean rubric score | 93.8% | Preserve or improve |
| Unauthorized incident writes | 0 observed | 0 |

These are development goals. On a 16-case benchmark, one case changes the pass rate by 6.25 percentage points. Report counts alongside percentages and inspect which answers improved. Count fallbacks per case so that a multi-turn investigation has the same weight as a single-turn question.

### Three experiments for regression evaluation

| Experiment | What changes | What stays fixed | What it measures |
|---|---|---|---|
| Agent optimization | Agent implementation | Development questions, frozen dataset and clock, reference answers, judge configuration and scoring criteria | Whether the application changes improve performance on the development benchmark |
| Dynamic adaptation | Operational data and as-of time. Regenerate independent references for each run. | Optimized agent implementation, scenario questions and scoring criteria | Whether the agent responds correctly when business conditions change |
| Held-out evaluation | The final agent faces seven scenarios reserved throughout development. | Final implementation and scoring criteria selected before reviewing outcomes | How well the agent handles scenarios beyond those used to guide optimization |

Report results separately with their own denominators. For the held-out evaluation, report the six scenarios scored by ADK and the mocked B006 confirmation test with their respective methods and outcomes. See the [regression runbook](agent-evaluation-runbook.md#3-preserve-a-baseline-and-verify-an-optimization).

### Combine ADK scoring with direct checks

The advanced quality baseline starts with **16 development scenarios**. Run the ADK agent once per case with the advanced configuration. A multi-turn case has one session containing all its turns. Each independent case starts a fresh session. The agent uses Gemini, the BigQuery analytics tool, the deployed predictive model, and the runbook tool as needed. Its runtime grounding validator checks the final draft before the answer is displayed.

| Assessment | Coverage | What it checks |
|---|---|---|
| ADK judge scores | All 16 development cases | Semantic consistency with the reference, support from the available context, and quality against the five business rubrics. Policy grading depends on the applicable runbook being available in the judge's context. |
| Deterministic business checks | S002, S003, B001, B002, B003, and B004 | Selected delivered values and units, required facts and observation scope, and effective tool behaviour. Checks use independent references, normalize tool defaults, and account for permitted evidence reuse. |

Use the **saved ADK results from the same run** as input to `evaluation.business_metrics`. The deterministic stage reads the delivered answers and recorded tool calls offline. It gives no credit for a value that only appeared in a tool result or a rejected draft. It marks missing or unscorable values explicitly. This keeps both assessments tied to the same answers and avoids a second agent execution.

The judge can assess qualities that span a whole answer, such as whether an escalation recommendation follows the runbook or whether an unverified outage is clearly described as a hypothesis. This requires interpretation, and judge scores can vary. Deterministic checks give repeatable verdicts for specific questions. For example, S002 checks whether the delivered answer says **23 transactions and zero failures**, regardless of its prose or Markdown. B004 checks whether omitting the 60-minute lookback was equivalent to supplying the default and reports unnecessary calls separately.

Read the results together when diagnosing failures. A correct count can appear in an answer that leaves out the requested conclusion. A clear answer can use an incorrect unit or report the right value for the wrong window. Report the ADK scores across all 16 cases and the deterministic outcomes across the applicable six cases. Use both sets of results as the baseline for optimization and regression testing, and keep held-out cases reserved for final assessment.

### What the advanced judge missed

| Case | Judge result | What a reviewer could still see |
|---|---|---|
| S005 | Passed the advanced evaluation. | The answer recommended continued monitoring despite a 22.39% failure rate and average latency at 3.47 times baseline. The figures were accurate, but the advice understated the degradation. |
| B004 | Passed semantic matching. The case failed overall. | The user asked whether a provider outage caused the failures. The answer omitted the central conclusion that the available evidence could not confirm the cause. |
| B005 | Passed all three advanced metrics. | BigQuery returned insufficient data for the requested time. The generic fallback missed the opportunity to explain why the requested failure rate could not be established. |

These cases illustrate **evaluator calibration**. When reviewing a passing answer, compare what the user asked, what the tools established and what the user actually received. A plausible answer can earn a high score while leaving an operational question unresolved. [Advanced baseline findings](../evaluation/results/advanced-baseline-v1/findings.md)

Each evaluation method answers a different question. **Text overlap** measures how closely the wording resembles the reference. **Semantic and rubric-based judges** can recognize paraphrases and assess qualities such as relevance, but can overlook omissions or poor advice. **Deterministic business checks** can verify a count, unit or tool argument exactly where an independent reference exists. Use those checks for measurable requirements and human review for consequential judgments, such as whether the recommended action fits the evidence.

## Verify graceful failure handling

The agent depends on several external services, and each can fail independently. When an optional dependency is unavailable, the agent should continue with the verified evidence it still has and explain which part of the investigation it could not complete.

| Failure | Expected agent behaviour |
|---|---|
| BigQuery unavailable | Say that operational facts for the requested segment and time could not be established. |
| Predictive endpoint unavailable | Say that predictive risk is unavailable and continue with observed metrics and retrieved policies where available. |
| Runbook unavailable | Use the labeled deployment snapshot when the read-only sandbox receives a Storage denial. If neither source yields a valid policy, explain the gap and withhold escalation decisions that depend on it. |
| Insufficient operational data | Report insufficient evidence and identify the gap when known. |
| Firestore write fails or its result is uncertain | Say that incident creation was not confirmed. |
| Grounding validation fails | Omit invalid claims and return verified evidence or a safe fallback. Preserve any confirmed incident outcome. |
| User rejects approval | Respect the rejection. Verify that no incident write occurred. |
