# System architecture and agent design

## What are we building?

One agent built with Google Agent Development Kit (ADK) helps a payment operations team distinguish routine variation from degradation that warrants on-call attention. Investigations use synthetic payments, time-bounded metrics and approved policy. A typical question might be:

> How far above normal is the failure rate for Northern European card payments, and should we escalate?

To answer, the agent combines three sources of evidence. Gemini interprets the question, chooses which tools to call, and puts the results together.

| Capability | Source | Question it helps answer |
|---|---|---|
| Descriptive analytics | BigQuery | What changed, when did it change, and how does it compare with normal? |
| Predictive analytics | XGBoost served on Vertex AI | How strongly does the model flag an incident in the next 30 minutes? |
| Business knowledge | Runbooks stored in Cloud Storage | What does the operating guidance recommend we check or do? |
| Generative reasoning | Gemini | How do these pieces of evidence fit together, and what remains uncertain? |

## Solution architecture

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
    Local["Local ADK Web<br/>Uses local credentials"]
    Deploy["Deployment CLI<br/>Packages the ADK agent"]

    subgraph Enterprise["Gemini Enterprise app project"]
        GE["Gemini Enterprise<br/>Registers the runtime"]
    end

    subgraph Ops["Operations project"]
        Runtime["Agent Runtime<br/>Read-only ADK agent"]
        Backends["Investigation backends<br/>Gemini and BigQuery<br/>Vertex AI and Cloud Storage"]
        Records["Managed sessions<br/>Cloud Logging and Trace"]
        Incidents["Firestore<br/>Incident records"]

        Runtime --> Backends
        Runtime --> Records
    end

    GE --> Runtime
    Deploy --> Runtime
    Local --> Backends
    Local -->|"ADK approval"| Incidents

    style Enterprise fill:#f8fafc,stroke:#94a3b8,color:#1e293b
    style Ops fill:#f8fafc,stroke:#94a3b8,color:#1e293b

    classDef access fill:#e0f2fe,stroke:#0369a1,color:#0c4a6e,stroke-width:1.5px
    class Local,GE access
    classDef process fill:#ede9fe,stroke:#6d28d9,color:#2e1065,stroke-width:1.5px
    class Runtime,Deploy process
    classDef data fill:#dcfce7,stroke:#15803d,color:#14532d,stroke-width:1.5px
    class Backends data
    classDef neutral fill:#f1f5f9,stroke:#64748b,color:#1e293b,stroke-width:1.5px
    class Records neutral
    classDef check fill:#fef3c7,stroke:#b45309,color:#78350f,stroke-width:1.5px
    class Incidents check
```

The Python SDK deploys the `AdkApp` to the Ops project. An administrator registers the deployed runtime by resource name in Gemini Enterprise. Signed-in users invoke the registered agent through the Discovery Engine service agent's project-level `roles/discoveryengine.serviceAgent` grant. [Deploy and register the agent](agent-deployment.md#validate-and-create-the-runtime)

Local tool calls use local Application Default Credentials (ADC). Agent Runtime uses its own service account for backend calls and enables ADK telemetry in the Ops project. The runtime account has a Firestore IAM role. The managed profile enforces read-only behaviour in application code by omitting the incident tool and blocking writes. [Runtime identities](agent-deployment.md#identity-separation)

## Tool and data boundaries

| Tool | Backend | Responsibility |
|---|---|---|
| `query_ops_data` | BigQuery | Retrieve scoped metrics and historical baselines. |
| `predict_incident_risk` | Vertex AI | Score risk over the next 30 minutes from model features. |
| `get_runbook` | Cloud Storage or approved deployment snapshot | Retrieve the relevant versioned policy. |
| `create_incident` | Firestore | Create an incident after explicit human approval in authorized local operation. |

The tools read the same logical BigQuery schema in two environments. `ops_live` is mutable and supports changing operational scenarios. `ops_eval_v1` is frozen for static regression tests. A configured reference timestamp aligns tool results with the intended observation window.

The predictive ML workflow prepares features in BigQuery, trains two XGBoost versions on chronological splits, registers them in Vertex AI, and serves the selected model through an online endpoint. The tool exposes an uncalibrated risk score. [Predictive ML workflow](predictive-ml-workflow.md)

## Walk through the question

1. **Check what happened.** The agent asks the BigQuery tool for card-payment metrics in Northern Europe and the relevant baseline. BigQuery calculates the failure rate from transaction counts.
2. **Check what might happen next when a forecast is relevant.** The prediction tool gets the model's features for the segment and calls the Vertex AI endpoint. The XGBoost model returns a risk score for the next 30 minutes from the observation time.
3. **Check what action is appropriate.** The agent retrieves the payment degradation runbook and uses its guidance to recommend next steps. An authorized local operator can request incident creation through the ADK approval prompt. The managed deployment stops at recommendations.

Gemini explains the evidence and its limits. A rise in failures shows that something changed. A high risk score can support acting sooner, but neither establishes the root cause. The answer should say what is observed, what is predicted, and which actions the runbook supports.

### Agent execution sequence

In the recorded Enterprise investigation, BigQuery reported 208 Northern European card payments and 34 failures in the 03:00–04:00 UTC window. The 16.35% failure rate was 6.32 times baseline. The agent paired these observations and the consecutive 15-minute windows with the P1 requirements in the packaged copy of the Payment Degradation Runbook, then recommended escalation. The prediction branch applies when the question calls for a forecast. An explicit incident request is a separate interaction. [Recorded Enterprise investigation](agent-deployment.md#smoke-test-4--policy-grounded-escalation-recommendation)

```mermaid
---
config:
  sequence:
    wrap: true
    mirrorActors: false
    messageMargin: 26
    noteMargin: 8
---
sequenceDiagram
    actor U as Operator
    participant A as ADK
    participant G as Gemini
    participant T as Tools

    U->>A: Investigate payment failures and advise on escalation
    A->>G: Send question and conversation context
    loop Tools selected for the investigation
        G-->>A: Request a tool call
        A->>T: Fetch metrics, a runbook, or a risk score
        T-->>A: Return scoped evidence or a failure
        Note over A,G: Save scoped evidence in session state
        A->>G: Return the tool result and evidence ID
    end
    G-->>A: Draft an answer with citations
    A->>A: Check claims against eligible session evidence
    A-->>U: Deliver checked claims or a verified fallback
```

ADK keeps `evidence_registry`, `last_grounding_validation`, and `last_operational_observation` in session state. The callback keeps a prior observation available for a follow-up when the response establishes a single eligible scope. The local approval check uses a separate session key. The write guard also blocks incident creation in evaluation mode. [Evidence handling](agent-grounding-and-evaluation.md#where-evidence-lives-in-adk-state)

When validation fails, the fallback can render verified facts and limitations. A managed runbook lookup denied by Cloud Storage can use the packaged policy snapshot.

## Where each component runs

When you launch the agent with `uv run adk web .` from the repository root, your computer runs the local ADK web server and the agent's Python code. The agent calls managed Google Cloud services for reasoning, analytics, prediction, and policy retrieval.

| Component | Runs or lives in |
|---|---|
| ADK Web interface | Your computer, through the local server and browser |
| Agent orchestration | Your computer, where ADK coordinates model and tool calls |
| Python function tools | Your computer, where the wrappers make cloud requests and return results to ADK |
| Gemini inference | Google Cloud, using the configured Gemini location (`global`) |
| Operational analytics | BigQuery in `europe-west1` |
| XGBoost inference | The Vertex AI prediction endpoint in `europe-west1` |
| Runbook documents | Cloud Storage in `europe-west1` |

For example, the Python BigQuery tool runs locally, but BigQuery executes the query. The same distinction applies to prediction: the local tool sends the features, and the Vertex AI endpoint calculates the score. In the managed deployment, Agent Runtime runs the same orchestration and tools and persists their conversation state. Gemini Enterprise in a separate project is the user-facing interface. [Deployment guide](agent-deployment.md)

## Identity, sessions and observability

| Boundary | Implementation |
|---|---|
| Local operator and deployer | The local agent uses the operator's ADC for tool calls. The deployer uses ADC to call the SDK and can receive `actAs` on the runtime account and object creation limited to the staging prefix. |
| Enterprise app project | Users sign in to Gemini Enterprise. Terraform grants its Discovery Engine service agent `roles/discoveryengine.serviceAgent` in the Ops project for cross-project integration. |
| Managed runtime | `ops-agent-runtime` has project-level access for Vertex AI, BigQuery jobs, sessions and telemetry, dataset-level reads and bucket-level reads. The account also has Firestore IAM. The incident restriction is enforced in code. Tool access uses the shared runtime identity. |
| Training jobs | `ops-ml-training` has distinct Vertex AI, BigQuery and logging grants. It reads the datasets and can read and write training objects in the artifacts bucket. |

The recorded sandbox runs Agent Runtime and the data services in `europe-west1`. Gemini inference uses the configured `global` endpoint. The managed profile uses `ops_live` at `2026-10-31T04:00:00Z`, with evaluation mode and diagnostics disabled. [Terraform IAM](../terraform/iam.tf) · [Runtime configuration](../deployment/deploy.py)

`AdkApp` uses managed sessions for conversation events and application state. The same user and session IDs let different client processes resume a conversation. Cloud Logging records errors, and the runtime enables ADK telemetry for model and tool tracing without enabling content capture. Session inspection shows what was persisted. Evaluation measures whether the delivered answer met the case requirements. [Session smoke test](agent-deployment.md#two-process-smoke-test) · [Observability](agent-deployment.md#observability-and-evaluation)

## Why use analytical tools instead of unrestricted SQL?

| Approach | Advantage | Trade-off |
|---|---|---|
| LLM-generated SQL | Can answer a wide range of ad hoc questions. | Query behavior is harder to predict, test, and constrain. |
| Parameterized analytical tools | Use known query logic with bounded inputs and results. | The agent can only answer questions supported by the available tools. |

This project uses **parameterized analytical tools** because we already know which operational metrics the agent needs. For example, Gemini can ask for payment failure metrics for Northern Europe card payments over a time window. The tool supplies the SQL and binds the region, channel, and timestamps as parameters. BigQuery runs the calculation, and Gemini explains the results.

This separation also helps us evaluate the agent. We can calculate the expected metrics independently for a known segment and time, compare them with the evidence returned by the tool, and check whether the agent's answer reflects that evidence.

## How the agent finds operational runbooks

The project has three small policies with known IDs. Gemini chooses a known ID, and the tool retrieves that document from Cloud Storage. The read-only sandbox can use an approved, labeled deployment snapshot when Storage denies the read.

| Runbook | What it covers | Example |
|---|---|---|
| [Payment Degradation (RB-001)](../data/runbooks/payment-degradation.md) | Payment degradation and escalation | Card failures are rising in Northern Europe. Check traffic volume, failure rate relative to baseline, and how long the degradation has lasted before recommending escalation. |
| [Predictive Incident Risk (RB-002)](../data/runbooks/predictive-risk.md) | Interpreting predictive risk | The model flags high risk while current metrics look normal. Check what additional evidence to gather and how to explain the score. |
| [Incident Management (RB-003)](../data/runbooks/incident-management.md) | Incident creation and management | An operator asks to open an incident. Check what confirmation is required, which fields to include, and how to handle duplicates. |

The three runbooks are synthetic demo policies. Direct lookup keeps each policy's thresholds, exceptions, and authorization rules together. The agent cites the retrieved version when it uses one to explain a recommendation.

## Human approval for Firestore writes

The managed profile exposes the three investigation tools and blocks incident writes in application code. Authorized local operation exposes the incident tool, which proposes an incident and requires explicit confirmation. Evaluation mode blocks Firestore writes even when a test reaches the confirmed execution path.

An `approved: bool` argument on `create_incident` would let Gemini supply `approved=True` in an ordinary tool call. That value is part of the model's proposal and cannot prove that a human authorized the write.

The application binds confirmation to the proposal and its evidence. Missing or rejected confirmation leads to no write. Changes to the proposal or verified evidence require fresh confirmation.

The [agent assembly](../agent/agent.py) chooses the tool registry from trusted process configuration. The [incident tool](../agent/tools/incident_tool.py) checks the ADK confirmation response and proposal hash, revalidates the evidence, then uses Firestore document creation with a deterministic ID. The [mocked confirmation test](../evaluation/results/holdout-v2/b006-confirmation.md) exercises the approval, rejection and evaluation write guards.

![ADK confirmation card with versioned runbook references and Reject and Approve controls](screenshots/09b-hitl-incident-confirmation.png)

_The confirmation card shows the policy references attached to the proposal and the controls for approving or rejecting it._

## Evaluation and deployment scope

Compare baseline and optimized agents on frozen cases, test adaptation against independently calculated references from changing operational data, and validate delivered answers against the evidence retrieved during each run. See the [reported results](../evaluation/results/final_summary.md), [evaluation design](agent-grounding-and-evaluation.md), and [reproduction runbook](agent-evaluation-runbook.md).

The sandbox uses a shared runtime identity and managed sessions. Multi-agent orchestration, a custom frontend, delegated user authorization, long-term memory, automated retraining, and production-scale payment processing are outside the current scope.
