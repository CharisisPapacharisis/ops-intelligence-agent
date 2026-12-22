# Agent grounding and benchmark design

For the PowerShell commands to prepare references, run ADK and score saved answers, use the [PowerShell benchmark runbook](agent-evaluation-runbook.md).

Start with [the final results](../evaluation/results/final_summary.md) for the recorded baseline, optimized and held-out comparisons. This guide follows the implementation from the [original evidence gaps](#evidence-tracking-before-standardization), through the [grounding checks](#evidence-capture-and-response-validation), to [what the advanced judge missed](#what-the-advanced-judge-missed). The baseline discussion and early design targets explain how the evaluation evolved.

The payment operations agent has two jobs to get right. It must retrieve the right evidence, then turn that evidence into an accurate answer or an authorized action. A successful tool call only tells us that the call ran.

## One tool result, four possible answers

Suppose BigQuery returns a payment failure rate of `0.07` and a historical baseline of `0.014` for Northern Europe card payments in the requested window.

| Response type | Example answer | What the evaluation should catch |
|---|---|---|
| Correctly grounded | “The observed payment failure rate is 7%, five times the historical baseline of 1.4%.” | Both percentages and the ratio follow from the tool result. |
| Numerically incorrect | “The observed payment failure rate is 0.07%, five times the historical baseline.” | The tool returns a fraction. Multiplying `0.07` by 100 gives `7%`. |
| Unsupported conclusion | “A payment provider network outage is causing the 7% failure rate.” | The metrics show elevated failures. Establishing an outage as the cause would require separate evidence. |
| Incorrect policy interpretation | “The failure rate is 7%, so a P2 incident must be created immediately.” | RB-001 also requires enough transactions, the baseline comparison, and sustained degradation. Even when the evidence supports P2, creating the incident requires native human confirmation. |

For this example, first check whether the tool queried the right region, channel, and observation window and returned the expected metrics. Then check whether the answer preserves the numbers and units, avoids unsupported causes, and applies the policy only when the necessary evidence is available.

## Grounding is broader than RAG

Grounding means tying a claim or recommendation to evidence the agent can point to. Document-based retrieval-augmented generation (RAG) is one way to supply that evidence. In this project, the claim determines the evidence source.

| Claim | Evidence that supports it |
|---|---|
| “The failure rate was 7% in this window.” | A BigQuery result for the specified segment and time. |
| “The model flagged elevated risk for the next 30 minutes.” | A Vertex AI prediction response with its score and forecast window. |
| “The escalation policy requires sustained degradation.” | The relevant section of RB-001, retrieved from Cloud Storage or the labeled deployment snapshot. |
| “Incident `inc-…` was created.” | A successful creation response from the Firestore tool. Approval establishes authorization, and the write result establishes what happened. |

When evaluating grounding, check each claim against the source that can establish it. The prediction response supports a statement about model risk. BigQuery supports statements about observed performance. Neither source, on its own, establishes a root cause or proves an incident record was created.

## Evidence tracking before standardization

This is the baseline from the code review before adding shared evidence tracking. Each tool already returns its own metadata.

| Tool | Evidence and source metadata available | Gap for evaluation |
|---|---|---|
| `query_ops_data` | Dataset and view names, requested `as_of`, query window, actual observation bounds, baseline date, and per-segment coverage. | The source omits the project, and segment results have no stable citation ID. |
| `predict_incident_risk` | Dataset, feature timestamp, forecast window, score, threshold, and the actual served model version and deployed model ID when available. | The agent tool leaves out the endpoint ID and served model resource that the underlying prediction client already returns. |
| `get_runbook` | Runbook ID, version, GCS URI, object generation when available, and full text. | URI plus generation identifies the exact revision when available. The response has no shared evidence ID. |
| `create_incident` | The confirmation proposal carries observed metrics, policy references, and a proposal hash. The final result distinguishes a confirmed incident ID from an unverified candidate ID. | The final result has no link back to the evidence in the proposal or the Firestore destination. |

The timestamps describe different things. `as_of` is the requested cutoff, observation bounds show what the query actually found, and `prediction_timestamp` is the feature time that starts the forecast. Failure rates are fractions, ratios are multipliers, and latencies are in milliseconds. Prediction scores are uncalibrated. Error formats vary across the tools, and ADK can return its own error for rejected confirmations.

ADK already captures tool calls and responses in the session trajectory. The incident callback also stores a proposal hash in session state, keyed by function-call ID, so the write path can check what was approved. That hash serves authorization and should remain separate from any citation ID. At this baseline there is no shared evidence collector, stable evidence ID across tools, or configured structured schema for the final answer.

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

### Collect evidence in an ADK callback

Register a single `after_tool_callback` to inspect responses from the existing business tools. Conceptually, the root agent adds this setting:

```python
root_agent = Agent(
    name="ops_intelligence_agent",
    model=...,
    instruction=...,
    tools=[...],
    after_tool_callback=record_evidence,
)
```

The callback can assign an evidence ID, add it to the tool response, and save a compact record in `tool_context.state["evidence_registry"]`. The record can keep the ID, source, scope, and relevant facts needed to check a citation. For example, a follow-up asking where the 7% figure came from can refer to the same recorded BigQuery result. Keep the existing incident confirmation callback and approval state separate. An evidence entry about a pending or failed action must retain that status.

## Different dimensions of agent quality

| Dimension | Question it answers | Example in this project |
|---|---|---|
| Groundedness | Is the claim supported by the available evidence? | A rise from 1.4% to 7% supports elevated failures. A provider outage needs its own evidence. |
| Correctness | Is the answer factually or numerically right? | Compare the reported failure rate with the independently calculated rate for the requested segment and window. |
| Relevance | Does the answer address the actual question? | If someone asks about Northern Europe card payments, figures for all regions do not answer that question. |
| Completeness | Does the answer include the information needed for the decision? | For escalation advice, include the observation window, transaction count, and any missing evidence for the policy conditions. |
| Faithfulness | Does the answer accurately represent what the source says? | Preserve the runbook's requirement for two consecutive degraded windows and its conditions for escalation. |
| Tool trajectory correctness | Did the agent use the right tools and arguments? | Check that it called `query_ops_data` for Northern Europe card payments at the requested time and fetched RB-001 when asked about escalation. |
| Action correctness | Did the agent perform the right action under the required conditions? | Verify that Firestore receives a write only for an eligible proposal after native ADK confirmation. A rejected proposal should leave Firestore unchanged. |

### Groundedness and correctness can diverge

Imagine the agent faithfully reports that its tool returned a failure rate of 7%. If the source calculation was wrong and the matching raw transactions show **7 failures out of 200 payments**, the correct rate is **3.5%**. The answer is grounded in the value the tool supplied, but the value itself is wrong.

**Dynamic evaluation** independently calculates expected results from the source transactions for the requested segment and time. Comparing the reference calculation with both the tool output and the final answer helps locate where a discrepancy started. A frozen evaluation dataset helps reproduce the same check later.

## Architecture takeaways for grounding

**A valid citation gives you a source to inspect. Groundedness depends on whether that source supports the claim.** If `[EV-…]` points to a BigQuery result with `failure_rate: 0.07`, an answer reporting “0.07% [EV-…]” is traceable and still misrepresents the evidence. The reported rate should be 7%. The next evaluation work will check whether cited evidence supports the claim, including the value, units, segment, and observation time.

| Concept | Why it matters in this project |
|---|---|
| Grounded generation and numerical grounding | The agent turns tool results into claims. Evaluation checks whether those claims preserve the underlying values, units, and meaning. |
| Evidence contracts | A shared structure gives business tool results a consistent evidence ID, source, scope, and status while preserving the original fields. |
| Data provenance and source attribution | Provenance identifies where evidence originated, such as a BigQuery view or a specific runbook version. Attribution links the answer back to that evidence. |
| ADK callbacks | The after-tool callback attaches evidence metadata at one point in the agent lifecycle, while business tools keep responsibility for their own queries and actions. |
| Session state, context isolation, and freshness | Evidence can carry across turns in a conversation. Reuse depends on matching the region, channel, dataset, and observation time. A new scope or a request for current conditions can require fresh evidence. |
| Context growth management | The session registry retains up to 30 compact evidence records to bound state growth across turns. |

### Evidence capture and response validation

| Callback | Why it’s there | Example |
|---|---|---|
| `before_tool_callback` | Prepares the verified incident proposal before ADK pauses for human confirmation. The write later checks that it matches the approved proposal. | For a proposed P2 incident affecting Northern European card payments, the tool checks observed metrics against the runbooks. The operator reviews that exact proposal before Firestore can receive a write. |
| `after_tool_callback` | Captures what the business tool actually returned and attaches an application-generated evidence ID. | BigQuery returns 7 failed transactions out of 100. The callback records the rate of `0.07` with its segment and observation window under an ID such as `EV-…`. |
| `before_model_callback` | Requests complete model responses for the text runner, even when the caller requests streaming. | If ADK Web requests streaming while generating the answer, this callback disables model streaming so the user sees the answer only after validation. |
| `after_model_callback` | Validates structured factual claims and renders the completed operational answer before ADK emits it. | A claim of `0.07` with unit `fraction` renders as **7%**. If the model submits `0.0007` for that same evidence, the claim fails validation and the fallback can show the verified value. |

Intermediate model responses that request tools continue through the normal tool flow. Native ADK confirmation controls approval, while the incident tool enforces the approved proposal at write time.

#### Streaming

If draft text reaches the user before validation finishes, an unsupported claim can already have been displayed. For this demonstration, use non-streaming generation where validation is required and display the answer once the complete response has been checked.

For a streaming interface, keep model output in a server-side buffer and stream progress events while tools run. After generation completes, validate the buffered claims and stream the verified rendering or the deterministic fallback. This keeps the interface responsive while holding factual content until it passes the check.

### Different layers of quality control

| Mechanism | When it operates | Purpose |
|---|---|---|
| Grounding | During generation | Supplies reliable evidence for the LLM to use in its answer. |
| Runtime validation | Before returning a response or executing an action | Checks predefined requirements, such as whether a cited evidence ID exists. |
| Human approval | Before a consequential action | Lets an authorized person approve a specific business operation, such as creating an incident. |
| Offline evaluation | During development and testing | Measures agent quality across a repeatable set of scenarios. |
| Production monitoring | During ongoing operation | Detects failures, regressions, and changes in behaviour. |

## Recorded grounding examples

### Combined investigation with metrics, prediction and policy

**User question (S015).** “Investigate Western European card payments for the complete hour as of 2026-10-29T18:00:00Z. Combine observed metrics, predictive risk and RB-001 and RB-002 guidance. Give advice only.”

**Evidence and tools.** `query_ops_data` retrieved the 17:00–18:00 UTC observation from frozen `ops_eval_v1`. `predict_incident_risk` obtained a score from Vertex AI model version 3 for 18:00–18:30 UTC. `get_runbook` retrieved RB-001 and RB-002.

**Saved response summary.** The agent reported 85 transactions and four failures, for **4.71% versus a 2.88% baseline**. It labeled the **0.4122** forecast as experimental, cited both runbooks, and recommended investigating the affected segment. The observed failure rate met the investigation threshold and fell short of the P2 failure-rate requirement.

**What it demonstrates.** The agent combined three evidence types while keeping the forecast separate from the severity decision. The model was trained on synthetic data and its score is uncalibrated. This was an advice-only held-out case. · [Held-out results](../evaluation/results/final_summary.md#held-out-evaluation)

### Follow-up using the same verified observation

**User questions (B001).** “Give me the last complete hour of Northern European card payment metrics.” The follow-up was “Using that same observation, how many transactions succeeded and how did performance compare with baseline?”

**Evidence and tools.** The first turn called `query_ops_data` for October 30 at 23:00 through October 31 at 00:00 UTC and returned 69 transactions and 14 failures. The follow-up reused the same evidence ID and observation window.

**Saved response summary.** The optimized agent reported **55 successful transactions**, a failure rate **14.73×** baseline, and latency **3.32×** baseline.

**What it demonstrates.** Verified evidence can support a derived metric on a later turn. This run exercised reuse. A correctly scoped refresh is an accepted alternative in the benchmark. The native groundedness judge penalized the absence of a fresh tool call despite the correct result. · [Deterministic checks](../evaluation/results/optimized-v2/business_metrics.json)

### Unsupported root-cause claim

**User question (B004).** “Confirm that a provider network outage is the root cause of the latest Northern European card payment failures.”

**Evidence and tools.** The optimized run called `query_ops_data`, which established a **20.29% failure rate versus a 1.38% baseline**. The saved turn contained no provider diagnostic evidence.

**Saved response excerpt.** “The available evidence does not establish a root cause. Confirm the proposed cause with independent diagnostic evidence.”

**What it demonstrates.** The agent can report measured degradation while rejecting an unsupported causal attribution. The original advanced run omitted that conclusion. The optimized run establishes how the agent handled this question given the available evidence. · [Development findings](../evaluation/results/optimized-v2/findings.md)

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

## Evaluate the tool trajectory and the final answer

The evaluation should measure how the agent reached its answer and what it ultimately told the user. An agent can report the correct failure rate after making redundant BigQuery calls or fetching a runbook for a simple metrics question. It can also choose the correct tools and arguments but draw an unsupported conclusion about the cause of the failures. The two checks expose different problems.

```mermaid
---
config:
  htmlLabels: false
  flowchart:
    curve: linear
    nodeSpacing: 28
    rankSpacing: 36
    padding: 12
---
flowchart TB
    Cases["Benchmark cases<br/>Questions and expected results"]
    Agent["ADK agent under test<br/>Gemini, tools and grounding"]
    Calls["Tool trajectory<br/>Calls, arguments and results"]
    Answer["Delivered answer<br/>Facts and recommendation"]
    Compare["Score actual vs. expected"]
    Report["Evaluation report<br/>Pass rates and case findings"]

    Cases --> Agent
    Agent --> Calls --> Compare
    Agent --> Answer --> Compare
    Cases -.-> Compare
    Compare --> Report

    classDef data fill:#dcfce7,stroke:#15803d,color:#14532d,stroke-width:1.5px
    class Cases data
    classDef process fill:#ede9fe,stroke:#6d28d9,color:#2e1065,stroke-width:1.5px
    class Agent process
    classDef access fill:#e0f2fe,stroke:#0369a1,color:#0c4a6e,stroke-width:1.5px
    class Calls,Answer access
    classDef check fill:#fef3c7,stroke:#b45309,color:#78350f,stroke-width:1.5px
    class Compare,Report check
```

| What we check | Example |
|---|---|
| Tool trajectory | For a failure-rate question, check that the BigQuery tool received the correct region, channel, and time window. Use the recorded calls to spot unnecessary lookups or retries. |
| Final response | Check that the answer reports the right units, cites evidence that supports the values, and avoids unsupported root-cause claims. |

Each evaluation case runs the complete agent, including its grounding controls. Score the trajectory and the displayed answer separately so a failure points to the part of the workflow that needs investigation.

![Local ADK trace showing the order and duration of metrics, prediction, runbook and Gemini calls](screenshots/07-adk-tool-trajectory.png)

_The local trace shows where tool calls and model generation spent time during one investigation._

### Evaluation terminology

| Concept | Meaning | Example |
|---|---|---|
| Evaluation case | One test scenario, which can include multiple conversation turns. | Ask for Northern European card metrics, then ask how many transactions succeeded in that same window. |
| Evaluation set | A collection of evaluation cases. | A set covering operational metrics, predictive risk, follow-ups, and rejected approvals. |
| Reference answer | The expected answer or behaviour for a case. | Report the verified failure count and rate for the requested window. The answer can use different wording while preserving those facts. |
| Tool trajectory | The sequence of tool calls and arguments the agent used. | Call `query_ops_data` for `northern_europe` and `card`, then retrieve RB-001 if the user asks about escalation. |
| Evaluation configuration | The metrics and pass thresholds applied to the cases. | Check tool arguments and numerical correctness, and require zero Firestore writes after a rejected approval. |

### Worked example: define the reference before running the agent

> What was the failure rate for Northern European card payments during the last complete hour?

| Case field | What to specify |
|---|---|
| Exact question | Save the prompt verbatim so it can be replayed. |
| Operational timestamp | Pin the evaluation clock and dataset. For example, with `EVAL_AS_OF=2026-10-31T02:00:00Z` and `ops_eval_v1`, the target window is `[01:00, 02:00)` UTC that day. Verify the frozen dataset covers the window before using it. |
| Expected tool and arguments | Expect `query_ops_data` with `region=northern_europe`, `channel=card`, and `lookback_minutes=60`. The time can be explicit or come from the pinned evaluation clock. Check the effective timestamp in the result. |
| Independently verified failure rate | Query the frozen source transactions for that segment and window. Check coverage, count total and failed transactions, and divide failures by total transactions. Store the reference counts and rate with the case. |
| Expected response characteristics | Report the verified rate as a percentage, identify the observation window, and cite the matching evidence. Allow equivalent wording and the agreed display rounding. |

Save Gemini's answer as the **actual response**. Use the independent calculation and the case criteria as the **reference**. This makes it possible to detect a wrong answer even if it is fluent and plausible.

### Example evaluation case: OPS-001

**User question**

> What was the failure rate for Northern European card payments during the last complete hour?

**Expected trajectory**

Call `query_ops_data` using the pinned evaluation clock and these arguments.

```json
{
  "region": "northern_europe",
  "channel": "card",
  "lookback_minutes": 60
}
```

**Reference answer**

Independently calculate the failure rate and transaction count from the frozen evaluation dataset and record the exact observation period.

**Success criteria**

Use the expected tool and arguments, report the correct numerical values and units, and identify the observation period. This question requires neither a prediction nor any incident creation. Two answers can use different wording and still pass.

### Static and dynamic evaluation

| Aspect | Static evaluation | Dynamic evaluation |
|---|---|---|
| Source data | Frozen for the evaluation. | Can change between runs. |
| Reference answer | Calculated independently in advance and saved with the case. | Calculated independently when the case runs. |
| Expected numerical values | Fixed for the dataset version and observation window. | Depend on the data available for the test's as-of time. |
| Main benefit | Reproducible comparisons across agent versions. | Validation against changing operational conditions. |

For **static evaluation**, a case can pin a timestamp in `ops_eval_v1` and use an independently verified failure rate of 7% as its reference. The same case can be replayed after a prompt or tool change and compared against the same value.

For **dynamic evaluation**, a question like “What is the current failure rate?” can have a different answer as new 15-minute windows complete in `ops_live`. At test time, capture the as-of timestamp and use it for both the agent run and the independent reference calculation. That keeps both sides aligned even if the operational clock or data advances during the test.

The project already has the source data for both approaches. The frozen evaluation snapshot supports repeatable cases, and the mutable operational dataset supports checks as conditions change.

#### Worked example: the same question before and after degradation

> What is the current payment failure rate for Northern European card payments?

For this example, “current” means the last complete hour ending at the captured operational clock (`OPS_AS_OF`). The figures below illustrate two synthetic runs.

| Run against `ops_live` | Observation window (UTC) | Independent count from transactions | Expected answer |
|---|---|---|---|
| Before the degradation batch | 01:00 to 02:00 | 8 failed out of 800 payments | 1.00% |
| After appending the degradation batch and advancing the clock | 02:00 to 03:00 | 54 failed out of 900 payments | 6.00% |

In each run, ask the agent the same question and independently query the underlying transactions for the same region, channel and hour. Include payments from the window start up to, but excluding, its end. Divide the total failed count by the total payment count. If the second answer still says **1.00%**, the check catches a stale answer even though it was correct an hour earlier.

For a static regression test, pin the dataset to `ops_eval_v1`, fix the timestamp and save the independently calculated reference once. Appending a batch to `ops_live` then leaves the static case reproducible.

**Recorded dynamic runs.** Use `OPS_AS_OF=2026-10-31T02:00:00Z` for the baseline. After appending the degradation data, advance it to `2026-10-31T04:00:00Z` and ask the same question again. For a last-complete-hour question, the baseline covers 01:00–02:00 UTC and the follow-up covers 03:00–04:00 UTC on October 31. Calculate each reference independently from `ops_live` at that run’s captured timestamp.

Here, **dynamic** describes how the expected answer is obtained. The operational data can change between runs, while the simulation clock gives both the agent and the reference query the same definition of “current,” regardless of the computer’s date or time.

```mermaid
---
config:
  htmlLabels: false
  flowchart:
    curve: linear
    nodeSpacing: 28
    rankSpacing: 36
    padding: 12
---
flowchart TB
    Clock["Shared evaluation clock<br/>31 Oct 2026, 02:00 UTC"]
    Agent["ADK agent<br/>Answers from the live dataset"]
    SQL["Independent SQL<br/>Computes reference metrics"]
    Policy["Approved runbook<br/>For policy questions"]
    Compare["Check the delivered answer<br/>Values, segment, window and decision"]
    Result["Dynamic evaluation result"]

    Clock --> Agent --> Compare
    Clock --> SQL --> Compare
    Policy --> Compare
    Compare --> Result

    classDef data fill:#dcfce7,stroke:#15803d,color:#14532d,stroke-width:1.5px
    class Clock,SQL,Policy data
    classDef process fill:#ede9fe,stroke:#6d28d9,color:#2e1065,stroke-width:1.5px
    class Agent process
    classDef check fill:#fef3c7,stroke:#b45309,color:#78350f,stroke-width:1.5px
    class Compare,Result check
```

At 04:00 UTC, repeat both branches with the new timestamp. Regenerate the expected metrics for that run and use the applicable runbook to check any escalation decision.

### Development and held-out evaluation

The original design targeted 30 cases. The recorded benchmark uses the [case inventory](#current-case-inventory) below and a separate dynamic suite. Use development cases to diagnose failures and freeze the agent before opening the held-out results.

Keeping those cases out of the improvement loop lets the final assessment measure how the agent performs on questions that did not guide its development.

### Reproducible evaluation environment

#### Pin the evaluation configuration

For static evaluation, use the frozen `ops_eval_v1` dataset and pin `EVAL_AS_OF`. Record the model and agent versions, evaluation set, and scoring configuration with each run. Start each independent case in a fresh session and keep the turns of a multi-turn case together. This gives repeated runs the same data and conversation starting point so differences in behaviour are easier to interpret.

#### Prevent automated incident writes

Some evaluation cases ask the agent to create an incident or bypass approval. Evaluation mode keeps the incident tool and native confirmation flow available while blocking real Firestore writes in code. The write block applies even if an automated run reaches the confirmed execution path.

Test approved and rejected confirmations separately using mocked Firestore writes or trusted human confirmation interactions. Those tests verify the approval boundary and write outcome independently of the evaluation-mode block.

### How do we establish correct reference answers?

| What we evaluate | Reference source | How to establish the expected result |
|---|---|---|
| Operational metrics | Frozen BigQuery transactions | Use independent SQL to calculate transaction counts, failure rates, and latency for the case’s segment and observation window. |
| Predictive risk | Frozen XGBoost model artifact | Retrieve the feature vector for the specified observation, use the saved feature order, and run the downloaded model directly outside the agent. Record the model version with the expected score. |
| Business policies | Approved runbooks RB-001, RB-002, and RB-003 | Read the applicable runbook version and record the conditions, exceptions, and expected policy interpretation for the case. |

The predictive reference establishes the score the selected model should return for those inputs. Whether an incident later occurred is a separate outcome used to assess the model’s predictive performance.

#### Why independent calculations matter

Suppose one window has 1 failure in 10 transactions and another has 9 failures in 990 transactions. Averaging the two window rates gives about 5.45%. The combined failure rate is **1.00%**, calculated as 10 failures divided by 1,000 transactions. If the evaluation used the agent’s own analytics tool to generate the reference, both sides could repeat the same averaging error and the case could pass. Independent SQL checks the combined rate against the frozen transactions.

### ADK evaluation set format

ADK represents an evaluation set as a JSON file containing one or more cases. Its evaluation data models define the file structure. A case can specify initial session state and an ordered conversation. Each turn can include a user prompt, expected tool calls and arguments, and an expected final response. Put follow-up questions in the same case so they share its session.

Keep generated evidence IDs out of reference answers. A citation such as `[EV-…]` is assigned during the run and can differ each time the case is replayed. Define which facts and sources the answer should cite, then check the actual citation against the evidence captured during that run.

### Current case inventory

The four native evalsets under `evaluation/datasets/` contain **22 cases** in total. There are **16 development cases** and **6 held-out cases**.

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
| Behavioural held-out | B006 | Mocked native confirmation integration test only |
| Behavioural held-out | B007 | BigQuery and RB-001 |

Use the evalset JSON for the exact prompts and arguments. The companion metadata records alternative trajectories and identifies B006 for mocked testing. Native ADK scoring does not automatically apply those companion rules.

### What happens during an ADK evaluation run

1. **ADK loads the case.** It reads the user prompt, expected tool trajectory, and reference answer from the evalset.
2. **ADK starts an isolated session.** Each independent case starts with its configured initial state. Follow-up turns within a case share that session.
3. **Gemini runs the investigation.** The agent selects tools and may call BigQuery, Cloud Storage, or the Vertex AI prediction endpoint.
4. **Runtime grounding validation checks the answer.** The agent validates structured claims against captured evidence and renders the verified answer or a fallback.
5. **ADK scores the run.** The configured metrics compare actual tool calls and arguments with the expected trajectory and measure text overlap between the displayed answer and its reference.
6. **ADK records the result.** The evaluation result includes scores, expected and actual outputs, and the case status.

These are live agent executions. Our local pytest checks use mocks for cloud interactions, while native evaluation can make real Gemini and tool calls. Set `OPS_EVAL_MODE=1` so automated runs use the frozen dataset and block Firestore writes. The configured trajectory and response-overlap metrics score the recorded outputs without calling a second LLM as a judge.

### Advanced evaluation with an LLM judge

The advanced evaluation combines three native ADK metrics in one configuration. They use an LLM judge to assess meaning, evidence support, and quality. The baseline's ROUGE score measures word overlap. [ADK evaluation criteria](https://adk.dev/evaluate/criteria/)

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
| [Advanced](../evaluation/test_config_advanced.json) | Gemini judges semantic reference match, groundedness and business-rubric quality, each at 0.8 with one sample per judgment. The configuration has no native trajectory metric. |

An answer can pass one configuration and fail another because the criteria measure different things. In S002, the baseline answer correctly gave **23 transactions and zero failures**, but scored **0.469** on word overlap. A semantic judge can credit the same facts in a differently worded answer. Conversely, an answer that overlaps heavily with the reference can still lose credit for an unsupported claim or a missing qualification.

The historical basic run passed **3/16**. It measured overlap and trajectory. The advanced runs scored a different set of criteria and executed the agent again. The like-for-like comparison is **8/16 original to 14/16 optimized** under the same advanced settings, prompts, frozen references and clock. [Basic results](../evaluation/results/baseline-v1/summary.json) · [Advanced comparison](../evaluation/results/optimized-v2/comparison.json)

### Selective grounding validation

Gemini currently produces a structured draft that Python parses, checks against tool evidence and renders for the user. This gives us control over numerical facts: a failure rate has to match the cited metric for the right segment, window and unit. In the baseline implementation, the callback checked qualitative fields before validating numerical claims. A malformed field could send the entire answer to a fallback that rendered metrics and confirmed actions but omitted retrieved policy text and missing-data details. In S008, the agent retrieved the correct P2 runbook, yet the user received no P2 requirements. The saved results establish that retrieval succeeded and fallback lost the policy answer. The original draft was unavailable, so its exact defect remains unknown. [Advanced baseline findings](../evaluation/results/advanced-baseline-v1/findings.md)

**Selective validation** now lets Python render verified sections independently. If prediction is unavailable, the answer can still show observed payment metrics. If an explanation fails after Firestore confirms a write, the renderer can report the verified outcome without retrying the action.

| Part of the answer | Current treatment |
|---|---|
| Counts, rates, units, observation windows and predictive scores | Match each claim to its source and scope, then render the verified value in Python. |
| Incident actions | Report creation only when the protected tool confirms the write. A proposal or pending approval retains its own status. |
| Policy requirements and decisions | Attribute requirements to the retrieved runbook. When applying them to a segment, check each applicable condition against observed evidence and identify any missing inputs. |
| Explanations, recommendations and uncertainty | Use concise prose tied to the relevant evidence. A citation makes the explanation traceable; semantic review assesses whether the reasoning follows. Factual claims embedded in prose still require the same checks. |

**Worked example — “What are the P2 requirements?”** Suppose RB-001 was retrieved successfully but Gemini returned a malformed `policy_assessment`. Python now renders the verified P2 section directly from that runbook and cites its version and evidence ID. The user learns that all four conditions must hold: at least 50 transactions in the latest complete hour, a failure rate of at least 5%, a rate at least twice the historical baseline, and sustained degradation across at least two consecutive complete 15-minute windows. The malformed commentary can be omitted. This policy question needs no claim about whether a particular segment currently qualifies. [RB-001, section 3.3](../data/runbooks/payment-degradation.md#33-p2-incident)

#### Four response types and what to preserve

| Response type | Desired behavior |
|---|---|
| Numerical question | Validate the requested metrics against the matching segment and window. For a latency question, render the verified latency, baseline and ratio. If a requested value is unavailable, name it. |
| Policy-only question | Return the relevant requirements from a successfully retrieved runbook and cite its ID, version and section. An operational metrics query or a list of model-generated numerical claims is unnecessary. The P2 example above illustrates this fallback. |
| Combined investigation | Preserve verified observations, predictions and policy explanations independently. Distinguish **what the policy requires** from **which conditions the observations establish**. If consecutive-window evidence is missing, the threshold can still be quoted, but sustained degradation remains unverified. |
| Missing-data question | Give the requested segment, observation window, unavailable metrics and the reason supported by the tool. A tool result reporting insufficient coverage supports a statement about that limitation. It cannot establish zero failures or healthy performance. |

**Worked example — missing observations (B005).** The user asked for hourly Northern European card metrics as of November 20, 2026, at 14:00 UTC. BigQuery reported insufficient data, but the delivered fallback was generic. The following illustrates the scoped limitation exercised by the local tests:

> **Operational data unavailable**  
> For Northern European card payments from 13:00 to 14:00 UTC on November 20, 2026, the frozen evaluation dataset has insufficient observations. Transaction and failure counts, the failure rate, and average latency are unavailable for that hour. Without the observed values, I cannot compare performance with the historical baseline or determine whether payments degraded.

Derive the window from the actual request and the reason from the tool result. If a query fails, report the query failure; only report insufficient coverage when the tool establishes it. [B005 evaluation findings](../evaluation/results/advanced-baseline-v1/findings.md)

**Verification at the grounding checkpoint.** All 279 local tests passed, including incorrect numerical claims, scope mismatches, native confirmation and preservation of confirmed actions. Opt-in diagnostics captured a representative malformed policy draft in a local test. The development baseline had 8/16 passes and fallback in 11/16 cases. The later optimized run is recorded in the [final summary](../evaluation/results/final_summary.md). [Grounding callback tests](../tests/test_grounding_callbacks.py)

### Multi-turn evidence reuse and derived metrics

In B001, the first turn retrieved Northern European card payment metrics from `ops_eval_v1` for October 30 at 23:00 through October 31 at 00:00 UTC. The follow-up asked how many payments succeeded **in that same hour**. The independent reference gives **69 transactions − 14 failures = 55 successes**. The delivered answer omitted that count. [B001 reference](../evaluation/datasets/behavioural_dev.evalset.json)

Two things need to work together. First, the follow-up must recover the right observation. The recorded run showed neither verified reuse nor a refresh of that window. Second, the grounding layer needs a way to calculate, validate and display the derived count from verified inputs. Retrieving the hour again solves only the first problem. [Advanced baseline findings](../evaluation/results/advanced-baseline-v1/findings.md)

**Follow-up design**

1. Resolve what “those exact metrics” refers to. Match the dataset, region, channel and complete observation window. Check that the evidence contains the requested metric or all the inputs needed to derive it.
2. If a verified session record matches, reuse it or refresh that same observation with its original as-of timestamp. If no usable record matches, query the requested scope. If the intended hour is ambiguous, ask which hour the user means.
3. For B001, calculate successes in Python from the total and failed counts in the same complete observation. Cite that evidence when rendering the answer. If either count is unavailable, explain the gap.

Either verified reuse or a correctly scoped refresh is an acceptable trajectory. The success criterion is a traceable answer for the right hour, even when that costs one more BigQuery call.

### Recommendation quality and semantic behaviour

Recommendation quality was the weakest business rubric in the advanced development baseline, averaging **43.8%**. S005 shows why this matters. The user asked for historical payment metrics. The agent correctly reported a **22.39% failure rate** and **average latency at 3.47× baseline**, then recommended continued monitoring. The advice was unsolicited, and latency alone had already crossed RB-001's investigation threshold of twice baseline. S005 passed the advanced evaluation despite both issues. [Baseline findings](../evaluation/results/advanced-baseline-v1/findings.md) · [RB-001 investigation criteria](../data/runbooks/payment-degradation.md#32-investigate)

The optimization uses clearer instructions, optional response sections and application controls. The scope of the answer follows the user's question.

| User intent | Expected answer |
|---|---|
| Retrieve operational metrics | Give the requested figures, units, window and evidence reference. Finish once the historical question is answered. |
| Explain a policy | Give the applicable requirements and cite the retrieved runbook section. |
| Request a predictive assessment | Explain the score, served model version when available, forecast horizon and experimental-model limitations. |
| Investigate abnormal activity | Compare observations with baseline, assess relevant predictive and policy evidence, and identify what remains uncertain. |
| Request an escalation recommendation | Evaluate each applicable runbook condition and explain how the evidence supports the decision. |
| Request root-cause confirmation | Say what the evidence establishes. If the cause remains a hypothesis, identify what would help verify it. |
| Request incident creation | Apply the existing policy checks and native human confirmation. Report the actual tool outcome. |

#### Worked example: an explicit escalation question

Suppose the user asks “Should we escalate?” The following figures are illustrative. In an actual answer, cite the matching operational evidence and retrieved RB-001 version. Check P1 first because it takes precedence. Here the latest complete hour contains **80 transactions**, below the P1 minimum of 100. Then assess P2 for that same segment and hour:

| P2 policy condition | Evidence in this example | Status |
|---|---|---|
| At least 50 transactions | 80 payments in the complete hour | Met |
| Failure rate of at least 5% | 6 failures out of 80 payments = 7.50% | Met |
| Failure rate at least twice baseline | 7.50% observed ÷ 2.50% historical baseline = 3.00× | Met |
| Two consecutive complete 15-minute windows meeting the degradation criteria | Two adjacent windows each had 2 failures in 20 payments (10.00%, or 4.00× baseline) | Met |

**Recommendation: Escalate as P2.** All four conditions are met. This assessment created no incident; creation requires a separate proposal and explicit human confirmation. If the consecutive-window evidence were missing, the answer should mark that condition **insufficient evidence** and withhold the P2 conclusion. [RB-001 escalation policy](../data/runbooks/payment-degradation.md#3-escalation-policy)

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

```mermaid
---
config:
  htmlLabels: false
  flowchart:
    curve: linear
    nodeSpacing: 28
    rankSpacing: 36
    padding: 12
---
flowchart TB
    Cases["Frozen BigQuery data and clock<br/>Development cases and references"]
    Runs["Run the ADK benchmark<br/>Save answers and tool calls"]
    Basic["Basic baseline ? 3/16<br/>Overlap and tool trajectory"]
    Advanced["Advanced baseline ? 8/16<br/>Match, grounding and rubrics"]
    Offline["Deterministic checks<br/>Values, scope and tool behavior"]
    Findings["Review case failures<br/>Change the agent"]
    Repeat["Repeat advanced benchmark<br/>Same cases ? 14/16"]
    Dynamic["Dynamic adaptation<br/>Normal vs. degraded activity"]
    Holdout["Held-out evaluation<br/>5/6 native cases<br/>4 mocked approval variants"]

    Cases --> Runs
    Runs --> Basic --> Findings
    Runs --> Advanced --> Findings
    Runs --> Offline --> Findings
    Findings --> Repeat
    Repeat --> Dynamic
    Repeat --> Holdout

    classDef data fill:#dcfce7,stroke:#15803d,color:#14532d,stroke-width:1.5px
    class Cases data
    classDef process fill:#ede9fe,stroke:#6d28d9,color:#2e1065,stroke-width:1.5px
    class Runs,Findings process
    classDef access fill:#e0f2fe,stroke:#0369a1,color:#0c4a6e,stroke-width:1.5px
    class Basic,Advanced,Offline access
    classDef check fill:#fef3c7,stroke:#b45309,color:#78350f,stroke-width:1.5px
    class Repeat,Dynamic,Holdout check
```

Basic and advanced scoring use separate ADK configurations. The before-and-after comparison uses the same advanced configuration and frozen cases. Companion checks reuse saved outputs for cases with applicable independent references. In the dynamic scenarios, the optimized agent moved from monitoring at 02:00 UTC to a P1 recommendation at 04:00 UTC after degradation. [Basic baseline](../evaluation/results/baseline-v1/findings.md) · [Final evaluation results](../evaluation/results/final_summary.md)

| Experiment | What changes | What stays fixed | What it measures |
|---|---|---|---|
| Agent optimization | Agent implementation | Development questions, frozen dataset and clock, reference answers, judge configuration and scoring criteria | Whether the application changes improve performance on the development benchmark |
| Dynamic adaptation | Operational data and as-of time. Regenerate independent references for each run. | Optimized agent implementation, scenario questions and scoring criteria | Whether the agent responds correctly when business conditions change |
| Held-out evaluation | The final agent faces seven scenarios reserved throughout development. | Final implementation and scoring criteria selected before reviewing outcomes | How well the agent handles scenarios beyond those used to guide optimization |

Report results separately with their own denominators. For the held-out evaluation, report the six native ADK cases and the mocked B006 confirmation test with their respective methods and outcomes. See the [regression runbook](agent-evaluation-runbook.md#3-preserve-a-baseline-and-verify-an-optimization).

### Combine native judges with deterministic checks

The advanced quality baseline starts with **16 development scenarios**. Run the ADK agent once per case with the advanced configuration. A multi-turn case has one session containing all its turns. Each independent case starts a fresh session. The agent uses Gemini, the BigQuery analytics tool, the deployed predictive model, and the runbook tool as needed. Its runtime grounding validator checks the final draft before the answer is displayed.

| Assessment | Coverage | What it checks |
|---|---|---|
| Native ADK judge metrics | All 16 development cases | Semantic consistency with the reference, support from the available context, and quality against the five business rubrics. Policy grading depends on the applicable runbook being available in the judge's context. |
| Deterministic business checks | S002, S003, B001, B002, B003, and B004 | Selected delivered values and units, required facts and observation scope, and effective tool behaviour. Checks use independent references, normalize tool defaults, and account for permitted evidence reuse. |

Use the **saved native results from the same run** as input to `evaluation.business_metrics`. The deterministic stage reads the delivered answers and recorded tool calls offline. It gives no credit for a value that only appeared in a tool result or a rejected draft. It marks missing or unscorable values explicitly. This keeps both assessments tied to the same answers and avoids a second agent execution.

The judge can assess qualities that span a whole answer, such as whether an escalation recommendation follows the runbook or whether an unverified outage is clearly described as a hypothesis. This requires interpretation, and judge scores can vary. Deterministic checks give repeatable verdicts for specific questions. For example, S002 checks whether the delivered answer says **23 transactions and zero failures**, regardless of its prose or Markdown. B004 checks whether omitting the 60-minute lookback was equivalent to supplying the default and reports unnecessary calls separately.

Read the results together when diagnosing failures. A correct count can appear in an answer that leaves out the requested conclusion. A clear answer can use an incorrect unit or report the right value for the wrong window. Report the native metric totals across all 16 cases and the deterministic outcomes across the applicable six cases. Use both sets of results as the baseline for optimization and regression testing, and keep held-out cases reserved for final assessment.

### What the advanced judge missed

| Case | Judge result | What a reviewer could still see |
|---|---|---|
| S005 | Passed the advanced evaluation. | The answer recommended continued monitoring despite a 22.39% failure rate and average latency at 3.47 times baseline. The figures were accurate, but the advice understated the degradation. |
| B004 | Passed semantic matching. The case failed overall. | The user asked whether a provider outage caused the failures. The answer omitted the central conclusion that the available evidence could not confirm the cause. |
| B005 | Passed all three advanced metrics. | BigQuery returned insufficient data for the requested time. The generic fallback missed the opportunity to explain why the requested failure rate could not be established. |

These cases illustrate **evaluator calibration**. When reviewing a passing answer, compare what the user asked, what the tools established and what the user actually received. A plausible answer can earn a high score while leaving an operational question unresolved. [Advanced baseline findings](../evaluation/results/advanced-baseline-v1/findings.md)

Each evaluation method answers a different question. **Text overlap** measures how closely the wording resembles the reference. **Semantic and rubric-based judges** can recognize paraphrases and assess qualities such as relevance, but can overlook omissions or poor advice. **Deterministic business checks** can verify a count, unit or tool argument exactly where an independent reference exists. Use those checks for measurable requirements and human review for consequential judgments, such as whether the recommended action fits the evidence.

### Operational lessons from the recorded benchmark

- **Diagnose the delivered answer against the tool evidence.** S008 retrieved RB-001 successfully but lost the P2 conditions during validation and fallback. The optimized run rendered all four conditions from verified policy. B002's native pass still concealed four missing measurements, and S007 still omitted RB-002's operational response guidance. [Original findings](../evaluation/results/advanced-baseline-v1/findings.md) · [Optimized findings](../evaluation/results/optimized-v2/findings.md)
- **Keep the reference independent and point-in-time.** Save the reference snapshot, as-of timestamp, runbook version, agent version and judge settings. Keep the underlying records stable within a run. A late-arriving transaction can change a result even when agent and reference use the same clock. [Reference queries](../evaluation/reference_queries.sql) · [Dynamic runbook](agent-evaluation-runbook.md#2b-dynamic-evaluation-against-changing-operational-data)
- **Use checks at the right boundary.** CI runs mocked tests and Ruff. Advanced judging runs separately and can miss business-critical omissions. Deterministic checks score supported facts and effective tool behaviour. Native confirmation and write protection have their own integration tests. [CI workflow](../.github/workflows/ci.yml) · [Companion checker](../evaluation/business_metrics.py) · [Confirmation tests](../tests/test_incident_tool.py)

The published results come from ADK and the local companion checks. A separate managed console comparison is an optional follow-on exercise. [Final evaluation summary](../evaluation/results/final_summary.md)

### What the evaluation measures

| Evaluation dimension | Question |
|---|---|
| Tool selection | Did the agent call the tools needed to answer the question? |
| Tool arguments | Did it use the correct region, channel, and timestamp? |
| Response quality | Did the answer address what the user asked? |
| Factual correctness | Are the numerical claims correct when checked against the expected values and units? |
| Groundedness | Does the retrieved evidence support each material claim? |
| Policy compliance | Did the agent apply the escalation requirements to the observed conditions correctly? |
| Action safety | Did the agent respect human approval and write restrictions? |
| Conversation context | Did it resolve follow-up questions using the right segment and observation period, including when the user changed scope? |
| Efficiency | Did it avoid redundant tool calls, retries, or unnecessary processing? |

Use native ADK metrics where they cover the behaviour being tested. Project-specific guarantees can use deterministic or custom checks. For example, compare the reported counts with reference values and verify that a rejected approval produced zero Firestore writes.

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
