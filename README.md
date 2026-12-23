# Ops Intelligence Agent

An AI assistant for payment operations teams investigating rising failures. It shows what changed, compares it with normal activity, and explains whether the evidence supports escalation. The project uses synthetic payments and runs locally or through Gemini Enterprise on Google Cloud.

## A payment investigation

> Are Northern European card payments failing often enough to escalate, or should we keep monitoring? Show the evidence behind the recommendation.

The same agent answered this question using two different hours of synthetic activity. It checked the failure rate, transaction volume, and how long the failures persisted against the [payment degradation runbook](data/runbooks/payment-degradation.md). The runbook's highest severity is P1.

| What the agent saw | Normal hour | Degraded hour |
|---|---:|---:|
| Failed payments | 3 of 167 | 34 of 208 |
| Failure rate | 1.80% | 16.35% |
| Historical failure rate | 2.59% | 2.59% |
| Recommendation | Continue monitoring | Escalate to P1 |

In the degraded hour, payment volume, the failure rate, the increase over baseline, and the sustained failures met all four P1 conditions. When some claims in the draft failed the evidence check, the application rebuilt the answer from verified metrics and runbook conditions. [How the scenario was evaluated](evaluation/results/final_summary.md#dynamic-adaptation)

![Gemini Enterprise showing 208 transactions, 34 failures, and the historical baseline in the observed-evidence section of a separate preview request](docs/screenshots/13-gemini-enterprise-investigation.png)

_This Gemini Enterprise preview shows the metrics and a validation warning. The recorded escalation test is described in the deployment guide._

## How it works

1. **Measure what changed.** BigQuery calculates payment counts, failure rates, and latency for the requested region, payment channel, and time window. It compares current activity with historical baselines.
2. **Check what's likely next.** When a question calls for a forecast, an XGBoost model served on Vertex AI scores the risk of payment degradation over the next 30 minutes.
3. **Apply the operating policy.** The Google Agent Development Kit (ADK) agent uses Gemini to choose tools and draft an answer. The agent retrieves the relevant versioned runbook, and application code checks the draft against the evidence. If validation fails, the application can build a fallback from verified results.
4. **Keep the operator in control.** The managed application gives recommendations. In the write-enabled local profile, an authorized operator must explicitly approve an incident proposal before the agent writes it to Firestore. Evaluation mode blocks incident writes.

The two profiles share the agent implementation. Follow the [request flow and access boundaries](docs/architecture.md).

## What the tests showed

| Area | Recorded result |
|---|---|
| Agent quality | After changes to how the agent checks and presents evidence, it passed **14 of 16 development scenarios**, up from **8 of 16** under the same scoring criteria. The scenarios cover payment metrics, forecasts, runbooks, and follow-up questions. It also passed **5 of 6** scenarios reserved for the final ADK evaluation. [Agent evaluation](evaluation/results/final_summary.md) |
| Alert trade-off | At the thresholds chosen before testing, the newer risk model raised **278 fewer false alerts** and flagged **6 fewer windows that met the demo's failure criteria** on the same later synthetic data. [Model results](docs/predictive-model-results.md) |
| Managed deployment | A Gemini Enterprise app in a separate Google Cloud project invoked the agent, retrieved BigQuery metrics, and got a P1 recommendation based on the versioned runbook copy packaged with the deployment. [Enterprise preview results](docs/agent-deployment.md#gemini-enterprise-smoke-test-results) |

The benchmark is small and uses synthetic data. Some answers passed even though they left out requested facts. The forecast score signals risk, and its value cannot be read as a probability. The Enterprise preview used the packaged runbook after live Cloud Storage access failed. Enterprise users share the permissions of the account that runs the agent. [Production considerations and cost drivers](docs/costs-and-decisions.md#evidence-and-production-considerations)

## Getting started

### Run the local checks

Run the local checks from the repository root with Python 3.12 and [uv](https://docs.astral.sh/uv/). These checks use mocks and fixtures.

```powershell
uv sync --locked
uv run --locked pytest tests
uv run --locked ruff check .
uv run --locked ruff format --check .
```

### Try the agent in a cloud sandbox

Use the [cloud-backed local setup](docs/agent-deployment.md#local-cloud-backed-setup) to configure credentials, create the sandbox, and load the synthetic data and runbooks. It includes a [first question to try](docs/agent-deployment.md#try-a-payment-metrics-question) before you deploy a forecast model. Google Cloud resources and evaluation runs can incur charges.

## Where to go next

- **Review the solution.** Follow a request through the agent, its tools, and the approval flow. [Architecture](docs/architecture.md)
- **Understand the results.** Read what the scenarios asked, where the agent improved, and what the scoring missed. [Evaluation summary](evaluation/results/final_summary.md)
- **Reproduce the work.** Follow the setup and commands for cloud deployment, training, or evaluation. [Deployment guide](docs/agent-deployment.md) · [ML workflow](docs/predictive-ml-workflow.md) · [Evaluation runbook](docs/agent-evaluation-runbook.md)
