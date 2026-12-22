# System architecture and agent design

## What are we building?

A single ADK agent helps a payment operations team distinguish routine variation from degradation that warrants on-call attention. Investigations use synthetic payments, time-bounded metrics and approved policy. A typical question might be:

> Why has the payment failure rate increased for card payments in Northern Europe, and should we take action?

To answer, the agent combines three sources of evidence. Gemini interprets the question, chooses which tools to call, and puts the results together.

| Capability | Source | Question it helps answer |
|---|---|---|
| Descriptive analytics | BigQuery | What changed, when did it change, and how does it compare with normal? |
| Predictive analytics | XGBoost served on Vertex AI | How strongly does the model flag an incident in the next 30 minutes? |
| Business knowledge | Runbooks stored in Cloud Storage | What does the operating guidance recommend we check or do? |
| Generative reasoning | Gemini | How do these pieces of evidence fit together, and what remains uncertain? |

## Solution architecture

```mermaid
flowchart TB
    Local["Local ADK Web<br/>Shared ADK agent · local ADC"]
    Deploy["Deployment CLI<br/>ADK code and dependencies"]
    subgraph Enterprise["Enterprise AI Workspace project"]
        GE["Gemini Enterprise<br/>Registration by runtime name"]
    end

    subgraph Ops["Ops Intelligence Agent project"]
        Runtime["Agent Runtime · AdkApp<br/>Shared ADK agent · read-only<br/>ops-agent-runtime service account"]
        Sessions["Managed sessions<br/>Events and state"]
        Backends["Investigation backends<br/>Gemini · BigQuery<br/>Vertex AI endpoint · Cloud Storage"]
        Telemetry["Cloud Logging<br/>Cloud Trace"]
        Incidents["Firestore<br/>Incident records"]

        Runtime --> Sessions
        Runtime --> Backends
        Runtime --> Telemetry
    end

    Deploy -->|"SDK create or update"| Runtime
    GE -->|"Invoke via cross-project IAM<br/>Discovery Engine service agent"| Runtime
    Local --> Backends
    Local -->|"With IAM access and ADK approval"| Incidents
```

The Python SDK deploys the `AdkApp` to the Ops project. An administrator registers the deployed runtime by resource name in Gemini Enterprise. Signed-in users invoke the registered agent through the Discovery Engine service agent's project-level `roles/discoveryengine.serviceAgent` grant. [Deploy and register the agent](agent-deployment.md#validate-and-create-the-runtime)

Local tool calls use local Application Default Credentials (ADC). Agent Runtime uses its own service account for backend calls and enables ADK telemetry in the Ops project. The runtime account has a Firestore IAM role. The managed profile enforces read-only behaviour in application code by omitting the incident tool and blocking writes. [Runtime identities](agent-deployment.md#identity-separation)

## Tool and data boundaries

| Tool | Backend | Responsibility |
|---|---|---|
| `query_ops_data` | BigQuery | Retrieve scoped metrics and historical baselines. |
| `predict_incident_risk` | Vertex AI | Score risk over the next 30 minutes from model features. |
| `get_runbook` | Cloud Storage or approved deployment snapshot | Retrieve the relevant versioned policy. |
| `create_incident` | Firestore | Create an incident after native confirmation in authorized local operation. |

The tools read the same logical BigQuery schema in two environments. `ops_live` is mutable and supports changing operational scenarios. `ops_eval_v1` is frozen for static regression tests. A configured reference timestamp aligns tool results with the intended observation window.

The predictive ML workflow prepares features in BigQuery, trains two XGBoost versions on chronological splits, registers them in Vertex AI, and serves the selected model through an online endpoint. The tool exposes an uncalibrated risk score. [Predictive ML workflow](predictive-ml-workflow.md)

## Walk through the question

1. **Check what happened.** The agent asks the BigQuery tool for card-payment metrics in Northern Europe and the relevant baseline. BigQuery calculates the failure rate from transaction counts.
2. **Check what might happen next when a forecast is relevant.** The prediction tool gets the model's features for the segment and calls the Vertex AI endpoint. The XGBoost model returns a risk score for the next 30 minutes from the observation time.
3. **Check what action is appropriate.** The agent retrieves the payment degradation runbook and uses its guidance to recommend next steps. An authorized local operator can request incident creation through the native ADK confirmation flow. The managed deployment stops at recommendations.

Gemini explains the evidence and its limits. A rise in failures shows that something changed. A high risk score can support acting sooner, but neither establishes the root cause. The answer should say what is observed, what is predicted, and which actions the runbook supports.

### Agent execution sequence

In the recorded Enterprise investigation, BigQuery reported 208 Northern European card payments and 34 failures in the 03:00–04:00 UTC window. The 16.35% failure rate was 6.32 times baseline. The agent paired these observations and the consecutive 15-minute windows with RB-001's P1 requirements from the labeled deployment snapshot, then recommended escalation. The prediction branch applies when the question calls for a forecast. An explicit incident request is a separate interaction. [Recorded Enterprise investigation](agent-deployment.md#smoke-test-4--policy-grounded-escalation-recommendation)

```mermaid
sequenceDiagram
    actor U as User
    participant A as ADK
    participant G as Gemini
    participant T as Tools
    participant S as Session

    U->>A: Assess card failures and escalation
    A->>G: Question and conversation context
    loop For each tool Gemini selects
        G-->>A: Function call
        alt Observed metrics
            A->>T: query_ops_data
            T->>T: Query BigQuery metrics and baseline
        else Escalation policy
            A->>T: get_runbook RB-001
            T->>T: Read Storage<br/>Managed 403 can use approved snapshot
        else Forecast requested
            A->>T: predict_incident_risk
            T->>T: Fetch BigQuery features and call Vertex AI endpoint
        end
        T-->>A: Scoped result or failure
        A->>S: record_evidence saves result with EV ID
        A->>G: Tool result with evidence metadata
    end
    G-->>A: Completed draft with citations
    A->>S: Read eligible current or prior evidence
    A->>A: validate_final_answer checks claims and scope
    alt Draft validates
        A->>A: Render checked claims and policy
    else Validation requires fallback
        A->>A: Render verified evidence and limitations
    end
    A->>S: Save validation and eligible observation
    A-->>U: Final grounded answer

    opt Separate request to create an incident
        U->>A: Request incident creation
        alt Managed read-only profile
            A-->>U: Incident tool unavailable
        else Local write-enabled profile
            A->>G: Incident request
            G-->>A: create_incident call
            A->>T: Verify eligibility and prepare proposal
            opt Eligible proposal
                A->>S: Save proposal hash by call ID
                A-->>U: Request native ADK confirmation
                U->>A: Approve or reject in ADK
                A->>T: Check confirmation and revalidate proposal
                alt Approved, unchanged and writes enabled
                    T->>T: Create Firestore incident record
                    T-->>A: Firestore write outcome
                else Rejected, changed or writes disabled
                    T-->>A: Blocked result
                end
            end
            A-->>U: Report incident outcome
        end
    end
```

ADK keeps `evidence_registry`, `last_grounding_validation`, and `last_operational_observation` in session state. The callback keeps a prior observation available for a follow-up when the response establishes a single eligible scope. The local approval check uses a separate session key. The write guard also blocks incident creation in evaluation mode. [Evidence handling](agent-grounding-and-evaluation.md#where-evidence-lives-in-adk-state)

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
| [RB-001](../data/runbooks/payment-degradation.md) | Payment degradation and escalation | Card failures are rising in Northern Europe. Check traffic volume, failure rate relative to baseline, and how long the degradation has lasted before recommending escalation. |
| [RB-002](../data/runbooks/predictive-risk.md) | Interpreting predictive risk | The model flags high risk while current metrics look normal. Check what additional evidence to gather and how to explain the score. |
| [RB-003](../data/runbooks/incident-management.md) | Incident creation and management | An operator asks to open an incident. Check what confirmation is required, which fields to include, and how to handle duplicates. |

### When different retrieval approaches fit

| Approach | Good fit | Example |
|---|---|---|
| Direct document retrieval | A small set of policies with known IDs and purposes. | The agent needs the incident creation policy, so it asks for `RB-003` and gets the whole runbook. |
| Keyword search | A larger collection where exact terms, identifiers, or error codes matter. | Search hundreds of support articles for the literal processor error code `PAY-4021`. |
| Vector search for retrieval-augmented generation (RAG) | A large collection where people describe the same problem in different words. | A user says “payments go through but never show up in the account.” Semantic search can find articles about delayed settlement that use different wording. |
| Hybrid retrieval with reranking | A complex collection where exact matches and meaning both matter. | Search for a processor error code and a description of a regional outage, then prioritize passages that match both the provider and the symptoms. |

Direct lookup fits this project because the three policies are short and the agent can select among them by purpose. It retrieves the whole policy, which keeps thresholds, exceptions, and authorization rules together. The agent can cite the runbook ID when explaining its recommendation. This is retrieval of external knowledge. The project skips the embeddings, chunking, and ranking pipeline used for larger search problems.

## Human approval for Firestore writes

The managed profile exposes the three investigation tools and blocks incident writes in application code. Authorized local operation exposes the native ADK incident tool, which proposes an incident and requires explicit confirmation. Evaluation mode blocks Firestore writes even when a test reaches the confirmed execution path.

An `approved: bool` argument on `create_incident` would let Gemini supply `approved=True` in an ordinary tool call. That value is part of the model's proposal and cannot prove that a human authorized the write.

The application binds confirmation to the proposal and its evidence. Missing or rejected confirmation leads to no write. Changes to the proposal or verified evidence require fresh confirmation.

The [agent assembly](../agent/agent.py) chooses the tool registry from trusted process configuration. The [incident tool](../agent/tools/incident_tool.py) checks the native confirmation and proposal hash, revalidates the evidence, then uses Firestore document creation with a deterministic ID. The [mocked confirmation test](../evaluation/results/holdout-v2/b006-confirmation.md) exercises the approval, rejection and evaluation write guards.

![ADK confirmation card with versioned runbook references and Reject and Approve controls](screenshots/09b-hitl-incident-confirmation.png)

_The confirmation card shows the policy references attached to the proposal and the controls for approving or rejecting it._

## Design and evaluation takeaways

- **Tool contracts make evidence predictable.** A contract defines what a tool accepts, what it returns, and what failure looks like. The prediction tool takes one region and payment channel. A successful result carries the observation time, forecast horizon, and serving metadata. If features are stale or the endpoint fails, it returns an unavailable status without a score. The agent can handle those cases explicitly, and tests can exercise them without calling the cloud.
- **Evaluate the agent's trajectory as well as its answer.** A trajectory is the observable sequence of tool calls, arguments, and results. For a question about rising failure rates and escalation, check whether the agent queried the right region, channel, and time, and whether it retrieved the escalation runbook before recommending action. A plausible answer can still come from the wrong segment or unsupported policy assumptions. A simple metrics question may only need one tool call.
- **Graceful degradation means answering what the evidence still supports.** If the prediction endpoint is unavailable, the agent can still explain the observed failure rate and apply a retrieved runbook where the evidence is sufficient. It should say that the forecast is unavailable. If the runbook is unavailable, it can report the metrics and any available risk score, while leaving policy thresholds and severity unverified.

The [parameterized analytics decision](#why-use-analytical-tools-instead-of-unrestricted-sql) keeps enterprise data access bounded. The [example investigation](#walk-through-the-question) shows how the predictive and generative parts work together: XGBoost supplies a numerical risk score, and Gemini explains what that score adds to the observed evidence and policy.

For practical examples and checks for tool use, answer quality, and authorized actions, see [Agent grounding and benchmark design](agent-grounding-and-evaluation.md).

## Evaluation and deployment scope

Compare baseline and optimized agents on frozen cases, test adaptation against independently calculated references from changing operational data, and validate delivered answers against the evidence retrieved during each run. See the [reported results](../evaluation/results/final_summary.md), [evaluation design](agent-grounding-and-evaluation.md), and [reproduction runbook](agent-evaluation-runbook.md).

The sandbox uses a shared runtime identity and managed sessions. Multi-agent orchestration, a custom frontend, delegated user authorization, long-term memory, automated retraining, and production-scale payment processing are outside the current scope.
