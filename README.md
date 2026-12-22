# Ops Intelligence Agent

Ops Intelligence Agent helps payment operations teams investigate rising failure rates and decide whether to escalate. A single Google Agent Development Kit (ADK) agent combines BigQuery observations, XGBoost forecasts served on Vertex AI, and versioned runbooks. Gemini selects tools and drafts the answer. Application code checks its claims against the evidence before displaying them.

## Business problem

An on-call operator needs to determine whether rising payment failures are sustained, how far they deviate from baseline, and which conditions in the runbook justify escalation.

> Using the latest complete hour of Northern European card payment activity and runbook RB-001, should we escalate to P1, investigate further, or continue monitoring? Explain which P1 conditions were met and cite the metrics and runbook. Do not create an incident.

![ADK Web investigation showing BigQuery, risk prediction and runbook calls above the observed payment metrics](docs/screenshots/06-adk-operational-investigation.png)

_The local ADK investigation combines metrics, prediction and policy lookups. The validation note shows that some claims could not be verified._

## Key outcomes

These are recorded results from synthetic data, a small agent benchmark, and sandbox smoke tests.

| Area | Result |
|---|---|
| Agent quality | **8/16 → 14/16** passing development cases under the same advanced evaluation settings. The first held-out run passed **5/6** native cases. [Saved evaluation results](evaluation/results/final_summary.md) |
| Risk alerts | **278 fewer false alerts** with v2 at its chosen cutoff on the held-out test split, at the cost of **6 fewer incidents caught**. [Model results](docs/predictive-model-results.md) |
| Managed deployment | Gemini Enterprise invoked the agent across GCP projects. A recorded manual retest reported **174 successful transactions** in a same-conversation follow-up. [Preview results](docs/agent-deployment.md#gemini-enterprise-smoke-test-results) |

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

The two execution paths share the ADK implementation. Local ADK Web uses Application Default Credentials. Gemini Enterprise invokes the read-only runtime through the app project's Discovery Engine service agent, and the runtime uses its own service account to reach the backends. Firestore writes require local IAM access and explicit ADK approval. [Architecture and identity boundaries](docs/architecture.md)

## Key technical capabilities

| Capability | How it works |
|---|---|
| Operational analytics | Parameterized BigQuery queries retrieve payment counts, failure rates, latency and historical baselines. [Analytics tool](agent/tools/bigquery_tool.py) |
| Predictive ML and Gemini | XGBoost scores next-30-minute incident risk from BigQuery features when a forecast is relevant. Gemini can incorporate that score alongside current observations and runbook guidance. [Prediction client](ml/predict.py) · [Agent configuration](agent/agent.py) |
| Grounding and fallback | The agent records tool results with evidence IDs, checks claims against eligible evidence, and renders verified facts and limitations when validation requires fallback. [Evidence registry](agent/evidence.py) · [Grounding callbacks](agent/grounding_callbacks.py) |
| Reproducible evaluation | Frozen `ops_eval_v1` cases support regression testing. Independent references from `ops_live` support evaluation against changing operating conditions. [Reference builder](evaluation/build_evalsets.py) · [Deterministic checks](evaluation/business_metrics.py) |

## Predictive ML version comparison

Both XGBoost versions were trained on Vertex AI with the same chronological splits. The alert cutoffs were selected on **1,799 validation observations** and fixed before scoring **2,224 test observations**, including 116 labeled incidents.

| Metric | v1 | v2 |
|---|---:|---:|
| Input features | 6 | 10 |
| Cutoff selected on validation | 0.4 | 0.5 |
| Validation F1 | 0.071 | 0.133 |
| Held-out test F1 | 0.285 | 0.497 |
| Held-out test average precision | 0.687 | 0.672 |
| Held-out test false alerts | 407 | 129 |
| Held-out test incidents caught | 87 | 81 |

V2 adds trailing-hour and baseline-relative features. At the selected cutoffs it reduced false alerts while catching fewer incidents. V1 retained slightly better ranking by average precision. [Model results and reproduction](docs/predictive-model-results.md)

## Agent evaluation before and after optimization

The before-and-after comparison held the 16 development cases, frozen references, clock and advanced judge settings fixed. Failure analysis drove changes to policy rendering, scoped evidence reuse and fallback. The earlier **3/16** basic run used trajectory and text overlap as a separate diagnostic.

| Advanced development benchmark | Original | Optimized |
|---|---:|---:|
| Passing cases | 8/16 | 14/16 |
| Cases that used fallback | 11/16 | 4/16 |
| Mean answer-completeness rubric score | 50.0% | 87.5% |
| Mean policy-faithfulness rubric score | 62.5% | 93.8% |

The optimized agent recovered RB-001's P2 criteria in S008. Deterministic checks also exposed a regression that native scoring missed. B002 passed the native evaluation while omitting four requested measurements. In a separate mocked confirmation test, all four approval, rejection and evaluation-mode variants passed. [Structured comparison](evaluation/results/optimized-v2/comparison.json) · [Case findings](evaluation/results/optimized-v2/findings.md) · [Mocked confirmation](evaluation/results/holdout-v2/b006-confirmation.md)

![ADK Web event log showing the incident tool's explicit confirmation prompt](docs/screenshots/09-hitl-incident-confirmation.png)

_In the write-enabled local profile, ADK asks the operator to approve the exact Firestore incident proposal._

## Dynamic adaptation with normal and degraded data

The same optimized agent answered the same questions against two hours of synthetic Northern European card activity on October 31, 2026. Each run used an independent reference for its observation window.

| Observation | Normal, 01:00–02:00 UTC | Degraded, 03:00–04:00 UTC |
|---|---:|---:|
| Transactions / failures | 167 / 3 | 208 / 34 |
| Failure rate / historical baseline | 1.80% / 2.59% | 16.35% / 2.59% |
| Average latency | 122.2 ms | 355.0 ms |
| Delivered recommendation | Continue monitoring | Recommend P1 |

Both runs passed **3/3** native cases. The degraded recommendation used fallback and retained the verified metrics and policy decision. [Dynamic evaluation results](evaluation/results/final_summary.md#dynamic-adaptation)

## Agent Runtime and Gemini Enterprise

The deployment CLI packages the ADK application and deploys an `AdkApp` to Agent Runtime in the Ops project. The Gemini Enterprise app registers the existing runtime from a separate project. The runtime uses its own service account for backend requests and persists events and state in managed sessions. The Enterprise preview returned BigQuery metrics and a policy-grounded P1 recommendation using the labeled RB-001 deployment snapshot. [Deployment and Enterprise integration](docs/agent-deployment.md)

![Gemini Enterprise response showing 34 failed payments out of 208 and a 2.59% historical failure baseline](docs/screenshots/13-gemini-enterprise-investigation.png)

_The read-only Enterprise preview reports a 16.35% failure rate against a 2.59% historical baseline and surfaces a validation warning._

| Execution profile | Incident capability |
|---|---|
| Local ADK Web | An authorized operator can explicitly approve a verified proposal before a Firestore write. Evaluation mode blocks writes. |
| Managed Agent Runtime | Investigation and recommendations only. The application omits the incident tool and enforces a write guard. |

## Getting started

From the repository root, use Python 3.12 and [uv](https://docs.astral.sh/uv/) to install the locked environment and run the local checks with mocks and fixtures.

```powershell
uv sync --locked
uv run --locked pytest tests
uv run --locked ruff check .
uv run --locked ruff format --check .
```

For a cloud-backed local run, configure `.env` from the [sample](.env.example), set up Application Default Credentials, and provision and load the data described in the [local setup guide](docs/agent-deployment.md#local-cloud-backed-setup). Then start ADK Web with `uv run --locked adk web .` and select `agent`. Forecasts need an active Vertex AI model deployment. Native evaluations and remote smoke tests use Google Cloud and can incur charges.

## Repository structure

| Path | Contents |
|---|---|
| [`agent/`](agent/) | ADK entry point, tools, evidence registry and grounding callbacks |
| [`data/`](data/) | Synthetic data generation, simulations, BigQuery SQL and runbooks |
| [`ml/`](ml/) and [`Makefile`](Makefile) | Training, model comparison, job definitions and online prediction |
| [`evaluation/`](evaluation/) | Case datasets, scoring configs, reference builder and saved results |
| [`terraform/`](terraform/) | Cloud infrastructure, IAM and budget configuration |
| [`deployment/`](deployment/) and [`scripts/`](scripts/) | Runtime deployment CLI and remote session smoke test |
| [`tests/`](tests/) and [GitHub Actions](.github/workflows/ci.yml) | Local verification and CI |
| [`docs/`](docs/) | Design, implementation and operations guides |

## Detailed documentation

| Topic | Guides |
|---|---|
| Solution design | [System architecture and agent design](docs/architecture.md) · [Decisions and costs](docs/costs-and-decisions.md) |
| Predictive ML | [Training and serving workflow](docs/predictive-ml-workflow.md) · [Model results](docs/predictive-model-results.md) |
| Agent quality | [Grounding and benchmark design](docs/agent-grounding-and-evaluation.md) · [PowerShell evaluation runbook](docs/agent-evaluation-runbook.md) · [Final results](evaluation/results/final_summary.md) |
| Cloud operations | [Agent Runtime and Gemini Enterprise deployment](docs/agent-deployment.md) · [Sandbox cleanup](docs/agent-deployment.md#pause-or-retire-the-sandbox) |

## Limitations and production considerations

- The agent results come from a small synthetic benchmark with one judge sample per judgment. B002 and S007 exposed remaining completeness and policy gaps. The predictive model emits an uncalibrated risk score. Production validation would need representative payment data, alert-cost criteria, and reliability measurements.
- Enterprise users share the runtime's backend permissions. A rollout with different user entitlements would need a separate authorization design.
- Live Cloud Storage reads from the managed runtime remain unresolved. The successful policy smoke test used a versioned deployment snapshot. [Production considerations](docs/costs-and-decisions.md#evidence-and-production-considerations)
