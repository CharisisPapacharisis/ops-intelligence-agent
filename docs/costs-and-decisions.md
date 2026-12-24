# Architecture decisions and sandbox costs

For a demo, the main cost distinction is between resources used on demand and a model replica kept ready to answer requests. The Agent Runtime sandbox can scale to zero. The prediction endpoint has separate replica settings, so even a model routed 0% of traffic can incur charges while deployed. [Cost drivers](#principal-cost-drivers) · [Architecture](architecture.md)

## Architecture decisions

| Decision | Alternative | Rationale |
|---|---|---|
| Single ADK agent | Multi-agent orchestration | The workflow does not require independent agent responsibilities. A single agent reduces complexity and simplifies evaluation. |
| Separate predictive ML model | Gemini-generated risk scores | Predictive risk must originate from a trained, quantitatively evaluated model rather than unsupported LLM reasoning. |
| Vertex AI custom training and serving | BigQuery ML only | Demonstrates the broader managed ML lifecycle, including training, experiments, model registration and endpoint deployment. |
| Runbook lookup by ID in Cloud Storage | Dedicated vector search infrastructure | Three known policies are easy to retrieve by ID. The agent gets the full policy, including thresholds and exceptions. |
| Frozen and mutable BigQuery datasets | Single continuously changing dataset | Separates reproducible regression evaluation from dynamic correctness evaluation. |
| [Agent Runtime](agent-deployment.md#why-agent-runtime-instead-of-cloud-run) | Custom Cloud Run hosting | Demonstrates managed agent deployment and session capabilities. |
| Existing interfaces | Custom frontend | ADK Web UI and Gemini Enterprise are sufficient for the project's objectives. |
| Core resources in `europe-west1` | Multiple independently selected regions | Keeps the recorded data and workload locations aligned. Gemini inference uses `global`. Review inference and storage locations independently for data residency. |
| Shared runtime service account and managed read-only mode | Delegated backend authorization and exposed mutation tools | Keeps the sandbox integration small. Backend access is shared across Enterprise users. Code guards block managed incident writes despite the runtime's Firestore IAM grant. |

## Security and operations trade-offs

- **Tool scope.** Fixed BigQuery queries bind segment and time and set a per-query scan limit. The limit controls each query's billed bytes. Request volume and downstream inference still contribute to spend. [Analytics tool](../agent/tools/bigquery_tool.py) · [Prediction client](../ml/predict.py)
- **Policy availability.** Managed Cloud Storage access returned a 403 in the recorded preview. The approved bundled runbook allowed a grounded recommendation with explicit snapshot provenance. Refreshing that copy requires redeployment. The published Terraform uses bucket-scoped read bindings for runtime access. [Runbook test and diagnostic](agent-deployment.md#smoke-test-3--cloud-storage-runbook-retrieval) · [IAM](../terraform/iam.tf)
- **Backend authorization.** The app invokes the runtime via a cross-project grant. Backend calls use the runtime account. For production, decide whether data entitlement must follow the end user and scope IAM and data access to that decision. Keep session, telemetry, runbook and incident retention requirements explicit. [Identity boundaries](architecture.md#identity-sessions-and-observability)

## Principal cost drivers

| Service | Cost driver | Mitigation |
|---|---|---|
| BigQuery | Storage and SQL processing | Small synthetic datasets and bounded queries |
| Vertex AI training | Training machine runtime | Small CPU-based XGBoost jobs |
| Vertex AI prediction | Deployed model replicas, including a warm replica with no routed traffic in the canary setup | Undeploy unused models from the endpoint |
| Gemini | Input and output tokens | Bounded context and efficient tool usage |
| ADK evaluation | Agent calls, tool calls and advanced judge requests | Small curated datasets and offline scoring of saved outputs |
| Agent Runtime | Serving instances, plus downstream model and tool usage | Zero minimum and one maximum instance in the sandbox. Allow for cold-start latency. |
| Cloud Storage | Stored artifacts and documents | Small document and model collections |
| Firestore | Document reads, writes and storage | Minimal incident workflow |
| Logging and tracing | Telemetry ingestion and retention | Cloud Logging and Trace with limited log volume |

![Agent Runtime container settings showing zero minimum instances, one maximum instance, 2 GiB memory, one CPU and concurrency two](screenshots/10b-agent-runtime-scaling-configuration.png)

_The Agent Runtime sandbox can scale to zero and is capped at one instance. The separate prediction endpoint has its own replica settings._

## Budget controls

Terraform configures a monthly project-scoped budget with email alerts when actual spend reaches 50%, 80% and 100% of the budget. Configure `budget_amount` and `budget_currency` in private `terraform.tfvars` to match the intended budget, including any console change you want to keep. This repository's budget sends alerts and does not cap consumption. [Budget definition](../terraform/budget.tf) · [Cloud Billing budgets](https://docs.cloud.google.com/billing/docs/how-to/budgets)

Review billing by service after training, online prediction and evaluation runs. The recorded evaluation artifacts include token and execution measures where available. Billed cost was unavailable for calculating cost per successful task. Follow the [cleanup workflow](agent-deployment.md#pause-or-retire-the-sandbox) when pausing or retiring the sandbox.

## Evidence and production considerations

| Status | What the repository establishes |
|---|---|
| Implemented | One ADK agent, bounded analytical tools, a predictive endpoint client, versioned runbook retrieval, application-level grounding, and guarded local incident creation. |
| Tested | The recorded synthetic benchmark covers frozen regression, dynamic adaptation and held-out questions. Mocked confirmation covers write authorization. Enterprise preview exercised metrics, a same-conversation follow-up and a recommendation using the policy snapshot. [Evaluation results](../evaluation/results/final_summary.md) · [Preview results](agent-deployment.md#gemini-enterprise-smoke-test-results) |
| Attempted | Managed live runbook retrieval failed with 403 in the recorded run. The snapshot test established fallback behaviour. [Runbook smoke test](agent-deployment.md#smoke-test-3--cloud-storage-runbook-retrieval) |
| Proposed for production | Validate on representative traffic and real incident definitions. Measure alert precision, false-negative cost, calibration, throughput, latency and availability. Resolve live policy access and review permissions, policy freshness and write auditability before expanding action scope. |
