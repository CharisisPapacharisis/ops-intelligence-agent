# System architecture and agent design

## What the agent decides

One agent built with Google Agent Development Kit (ADK) helps a payment operations team distinguish routine variation from degradation that warrants on-call attention. Investigations use synthetic payments, time-bounded metrics and approved policy. A typical question might be:

> How far above normal is the failure rate for Northern European card payments, and should we escalate?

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

The deployment CLI packages the ADK agent for the Ops project. An administrator registers the runtime by resource name in Gemini Enterprise. Local ADK Web runs the same agent code. [Deployment guide](agent-deployment.md#validate-and-create-the-runtime)

## Tool and data boundaries

| Tool | Backend | Responsibility |
|---|---|---|
| `query_ops_data` | BigQuery | Retrieve scoped metrics and historical baselines. |
| `predict_incident_risk` | Vertex AI | Score risk over the next 30 minutes from model features. |
| `get_runbook` | Cloud Storage or approved deployment snapshot | Retrieve the relevant versioned policy. |
| `create_incident` | Firestore | Create an incident after explicit human approval in authorized local operation. |

Both BigQuery datasets use the same schema. `ops_live` changes as simulation batches arrive, while `ops_eval_v1` holds a frozen snapshot for repeatable tests. A configured clock sets the observation window. For forecasts, the prediction tool reads BigQuery features and returns the endpoint's uncalibrated score. [Predictive ML workflow](predictive-ml-workflow.md)

## Walk through the question

In the recorded Enterprise investigation, BigQuery returned 34 failures in 208 Northern European card payments in the 03:00–04:00 UTC window. The agent checked the rate (16.35%, or 6.32 times baseline), volume and consecutive 15-minute windows against the packaged runbook before recommending P1. The agent calls the prediction tool when the question also asks about future risk. [Recorded Enterprise investigation](agent-deployment.md#smoke-test-4--policy-grounded-escalation-recommendation)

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

ADK keeps evidence available for follow-ups. For example, “How many of those payments succeeded?” can use the prior hour's total and failed counts. A different segment needs evidence for the new scope. [Evidence handling](agent-grounding.md#where-evidence-lives-in-adk-state)

## Where each component runs

ADK Web runs the interface, orchestration and Python tool wrappers on your computer. Agent Runtime hosts that same orchestration and tool code for Gemini Enterprise and persists conversation state. Both profiles call BigQuery, the Vertex AI prediction endpoint and Cloud Storage in `europe-west1` in the recorded setup. Gemini inference uses the configured `global` location. [Deployment guide](agent-deployment.md)

## Identity, sessions and observability

| Boundary | Implementation |
|---|---|
| Local operator and deployer | The local agent uses the operator's Application Default Credentials (ADC). The deployer uses ADC to call the SDK and can receive `actAs` on the runtime account and object creation limited to the staging prefix. |
| Enterprise app project | Users sign in to Gemini Enterprise. Terraform grants its Discovery Engine service agent `roles/discoveryengine.serviceAgent` in the Ops project for cross-project integration. |
| Managed runtime | `ops-agent-runtime` has project-level access for Vertex AI, BigQuery jobs, sessions and telemetry, dataset-level reads and bucket-level reads. The account also has Firestore IAM. The incident restriction is enforced in code. Tool access uses the shared runtime identity. |
| Training jobs | `ops-ml-training` has distinct Vertex AI, BigQuery and logging grants. It reads the datasets and can read and write training objects in the artifacts bucket. |

The recorded runtime uses `ops_live` at `2026-10-31T04:00:00Z`, with evaluation mode and diagnostics disabled. User and session IDs let different clients resume a conversation. ADK telemetry traces model and tool calls without content capture. [Runtime configuration](../deployment/deploy.py) · [Terraform IAM](../terraform/iam.tf) · [Session smoke test](agent-deployment.md#two-process-smoke-test)

## Why use analytical tools instead of unrestricted SQL?

Gemini supplies the region, payment channel and time window. The tool binds those values to a fixed query. This limits the questions to supported metrics and makes both query behavior and expected results easier to test. [BigQuery tool](../agent/tools/bigquery_tool.py)

## How the agent finds operational runbooks

The project has three small policies with known IDs. Gemini chooses a known ID, and the tool retrieves that document from Cloud Storage. The read-only sandbox can use an approved, labeled deployment snapshot when Storage denies the read.

| Runbook | What it covers | Example |
|---|---|---|
| [Payment Degradation (RB-001)](../data/runbooks/payment-degradation.md) | Payment degradation and escalation | Card failures are rising in Northern Europe. Check traffic volume, failure rate relative to baseline, and how long the degradation has lasted before recommending escalation. |
| [Predictive Incident Risk (RB-002)](../data/runbooks/predictive-risk.md) | Interpreting predictive risk | The model flags high risk while current metrics look normal. Check what additional evidence to gather and how to explain the score. |
| [Incident Management (RB-003)](../data/runbooks/incident-management.md) | Incident creation and management | An operator asks to open an incident. Check what confirmation is required, which fields to include, and how to handle duplicates. |

The three runbooks are synthetic demo policies. Direct lookup keeps each policy's thresholds, exceptions, and authorization rules together. The agent cites the retrieved version when it uses one to explain a recommendation.

## Human approval for Firestore writes

Only write-enabled local operation exposes the incident tool. The tool checks the user's ADK confirmation against the proposal hash, revalidates the evidence, and creates the Firestore document with a deterministic ID to prevent duplicates. A model-supplied flag cannot authorize a write. Changes to the proposal or evidence require fresh confirmation, and evaluation mode blocks all incident writes. [Agent assembly](../agent/agent.py) · [Incident tool](../agent/tools/incident_tool.py) · [Mocked approval test](../evaluation/results/holdout-v2/b006-confirmation.md)

![ADK confirmation card with versioned runbook references and Reject and Approve controls](screenshots/09b-hitl-incident-confirmation.png)

_The confirmation card shows the policy references attached to the proposal and the controls for approving or rejecting it._

## Evaluation and deployment scope

The benchmark runs the same frozen cases before and after an agent change. A second experiment holds the agent fixed and changes the operational data to check whether the decision changes. Direct checks compare selected delivered answers with independently calculated references. [Reported results](../evaluation/results/final_summary.md) · [Benchmark runbook](agent-evaluation-runbook.md)

The sandbox uses a shared runtime identity and managed sessions. Multi-agent orchestration, a custom frontend, delegated user authorization, long-term memory, automated retraining, and production-scale payment processing are outside the current scope.
