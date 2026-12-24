# Ops Intelligence Agent

An AI assistant for payment operations teams deciding whether to monitor, investigate, or escalate a rise in failures. An operator asks about a region and payment channel in plain language and gets a recommendation backed by transaction counts, a historical baseline, and the relevant runbook. The demo uses synthetic payments and runs through local ADK Web or Gemini Enterprise.

## Why it matters

Imagine an on-call operator sees card failures rising. Before escalating, they need to know how many payments were affected, how unusual the rate is for that region and channel, and whether the problem lasted long enough to meet policy. Escalating every spike creates noise for responders. Waiting through sustained degradation can leave customers unable to pay.

The agent brings those checks into one conversation and shows the evidence behind its advice. That gives the operator a decision they can verify and hand off. A later question like “How many of those payments succeeded?” can reuse the same observation, so both answers refer to the same payment segment and hour.

## A payment investigation

> Are Northern European card payments failing often enough to escalate, or should we keep monitoring? Show the evidence behind the recommendation.

The same agent answered this question for two hours of synthetic activity. P1 is the demo's highest severity. [Payment degradation runbook](data/runbooks/payment-degradation.md)

| What the agent saw | Normal hour | Degraded hour |
|---|---:|---:|
| Failed payments | 3 of 167 | 34 of 208 |
| Failure rate | 1.80% | 16.35% |
| Historical failure rate | 2.59% | 2.59% |
| Recommendation | Continue monitoring | Escalate to P1 |

The degraded hour met all four P1 conditions for volume, failure rate, increase over baseline, and sustained failures. The application rebuilt the recommendation from verified metrics and policy after the draft failed validation. In a separate Enterprise preview retest, the follow-up reported **174 successful payments**, matching 208 total minus 34 failed. [Dynamic benchmark results](evaluation/results/final_summary.md#dynamic-adaptation) · [Managed follow-up test](docs/agent-deployment.md#smoke-test-2--managed-conversational-state)

![Gemini Enterprise showing 208 transactions, 34 failures, and the historical baseline in the observed-evidence section of a separate preview request](docs/screenshots/13-gemini-enterprise-investigation.png)

_A separate Gemini Enterprise preview shows the degraded-hour metrics and a validation warning. [Recorded escalation test](docs/agent-deployment.md#smoke-test-4--policy-grounded-escalation-recommendation)_

## What the project demonstrates

- **Combine analytics, predictive ML, and operating policy.** Gemini uses the Google Agent Development Kit (ADK) to select tools and explain their results. BigQuery calculates what happened, and an XGBoost model served on Vertex AI scores risk for the next 30 minutes when a forecast is useful. A high score can prompt a closer look. An escalation recommendation depends on whether the observed payments meet the versioned runbook's conditions. [Architecture](docs/architecture.md) · [Predictive ML workflow](docs/predictive-ml-workflow.md)
- **Make recommendations traceable to evidence.** The application checks draft claims against tool results for the right region, channel, and time window. A spike can support a finding of degradation. Confirming a provider outage would require provider diagnostics. When a draft fails validation, the application can deliver verified facts and explain what's missing. [Grounding guide](docs/agent-grounding.md)
- **Keep the decision and the write under operator control.** The managed Gemini Enterprise app provides advice. The write-enabled local profile can propose an incident and requires approval of that proposal before creating a Firestore record. An evaluation run can exercise the approval flow with writes blocked. [Approval flow](docs/architecture.md#human-approval-for-firestore-writes)
- **Measure whether the agent improved.** Frozen questions and data let us compare two agent versions on the same task. Changing the simulated payment activity tests whether the same agent adapts its advice. Direct checks catch gaps in delivered answers that a judge can miss. One passing response gave the correct failure rates after a scope change but omitted the requested counts and latency. [Agent evaluation](evaluation/results/final_summary.md#agent-optimization)

## What the tests showed

| Area | Recorded result |
|---|---|
| Agent quality | On the same frozen scenarios and scoring rules, the updated agent passed **14 of 16**, up from **8 of 16**. It passed **5 of 6** reserved scenarios. Direct checks found requested facts missing from some passing answers. [Agent evaluation](evaluation/results/final_summary.md) |
| Alert trade-off | At the thresholds chosen before testing, the newer risk model raised **278 fewer false alerts** and flagged **6 fewer windows that met the demo's failure criteria** on the same later synthetic data. [Model results](docs/predictive-model-results.md) |
| Managed deployment | A Gemini Enterprise app in a separate Google Cloud project invoked the agent, retrieved BigQuery metrics, and got a P1 recommendation based on the versioned runbook copy packaged with the deployment. [Enterprise preview results](docs/agent-deployment.md#gemini-enterprise-smoke-test-results) |

The benchmark is small and synthetic, and the forecast score is uncalibrated. The Enterprise preview used a packaged runbook after live Cloud Storage returned a 403. Enterprise users share the runtime account's backend permissions. [Production considerations and costs](docs/costs-and-decisions.md#evidence-and-production-considerations)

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

Set up the sandbox and try a BigQuery-only question before deploying a forecast model. Google Cloud resources and evaluation runs can incur charges. [Local setup](docs/agent-deployment.md#local-cloud-backed-setup) · [First question](docs/agent-deployment.md#try-a-payment-metrics-question)

### Reproduce the work

[Deploy the agent](docs/agent-deployment.md) · [Train and serve the model](docs/predictive-ml-workflow.md) · [Run the benchmark](docs/agent-evaluation-runbook.md)
