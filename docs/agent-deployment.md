# Deploy the agent and connect Gemini Enterprise

Use local ADK Web to try the agent in your own Google Cloud sandbox. For a managed demo, deploy the same agent to Agent Runtime and register it in Gemini Enterprise. The managed profile recommends actions and blocks incident creation. The write-enabled local profile supports an explicit approval flow. [Architecture](architecture.md)

- **Try a first question** after [local setup](#local-cloud-backed-setup).
- **Deploy or register** from [runtime setup](#validate-and-create-the-runtime).
- **Review what was tested** in the [Enterprise preview results](#gemini-enterprise-smoke-test-results).

## Local cloud-backed setup

1. **Configure the workstation.** From the repository root, install the locked Python 3.12 environment. The cloud workflow also uses Google Cloud CLI and Terraform. Managed ML training adds GNU Make and Docker. Set the project, locations, BigQuery dataset and bucket in the local `.env`. CLI sign-in covers `gcloud` and `bq`; Application Default Credentials (ADC) cover the Python clients and Terraform Google provider.

   ```powershell
   uv sync --locked
   if (-not (Test-Path .env)) { Copy-Item .env.example .env }
   gcloud.cmd auth login
   gcloud.cmd auth application-default login
   ```

2. **Provision the sandbox.** Copy `terraform/terraform.tfvars.example` to `terraform/terraform.tfvars` and set the project, region and billing values. Match the project and region in `.env`, then review and apply the Terraform plan. Terraform creates the data stores, IAM, budget and an empty prediction endpoint. You can ask metrics questions once the data is loaded. Forecast serving, the managed agent and Gemini Enterprise registration each have their own setup steps. [Terraform inputs](../terraform/terraform.tfvars.example) · [Terraform commands](#terraform-and-the-deployer-identity)

3. **Load data and policy.** Set `BQ_DATASET=ops_live` in `.env`. Use the bucket name from `GCS_BUCKET` for `YOUR_ARTIFACTS_BUCKET`. The default load requires an empty table. If you also plan to run the benchmark or train a model, take the frozen snapshot before appending simulation batches. [Snapshot setup](agent-evaluation-runbook.md#2a-static-regression-against-frozen-data)

   ```powershell
   uv run --locked python -m data.generate_data
   uv run --locked python -m data.load_bigquery
   uv run --locked python -m data.deploy_views --dataset ops_live
   $ArtifactsBucket = 'YOUR_ARTIFACTS_BUCKET'
   gcloud.cmd storage cp --no-clobber data/runbooks/payment-degradation.md data/runbooks/predictive-risk.md `
     data/runbooks/incident-management.md "gs://$ArtifactsBucket/runbooks/"
   ```

4. **Run ADK Web.** Set `OPS_READ_ONLY=1` in PowerShell (`$env:OPS_READ_ONLY = '1'`) for a read-only local run. Run `uv run --locked adk web .`, open the local address printed by ADK, and select `agent`.

### Try a payment metrics question

> In the latest complete hour, how many Northern European card payments failed, and how did the failure rate compare with the historical baseline?

This question only needs BigQuery. When the question gives no timestamp, the demo uses `OPS_AS_OF` as its clock. By default, that clock is midnight UTC at the start of October 31, 2026, so the agent looks at the final hour of October 30. The recorded Enterprise preview used **04:00 UTC on October 31** and looked at **03:00–04:00 UTC**. To reproduce that later window locally, load the degraded batch and set `OPS_AS_OF` to the end of that hour before starting ADK Web. [Load the degraded batch](agent-evaluation-runbook.md#measure-the-degraded-window)

For forecast questions, deploy the model and set `VERTEX_ENDPOINT_ID`, `VERTEX_MODEL_ID`, and `VERTEX_MODEL_VERSION=v2` in `.env`. [Training and serving workflow](predictive-ml-workflow.md#reproduce-training-and-serving)

## Why Agent Runtime instead of Cloud Run?

Agent Runtime hosts the ADK agent and persists conversations in managed sessions. The project uses it because Gemini Enterprise can register the deployed ADK agent directly. Cloud Run is a general-purpose host that gives the application more control over the container and session backend. [Agent Runtime quickstart](https://docs.cloud.google.com/gemini/platform/build/runtime/quickstart-adk) · [ADK on Cloud Run](https://adk.dev/deploy/cloud-run/)

## What gets deployed

The [deployment CLI](../deployment/deploy.py) wraps the existing ADK agent in an `AdkApp`. The SDK stages the application bundle in Cloud Storage and Google installs its dependencies for managed serving.

| SDK input | Contents |
|---|---|
| `requirements` | `deployment/requirements.txt` pins the dependencies installed by the managed build. |
| `extra_packages` | The agent code, prediction client and required local modules, plus the three approved runbook snapshots. |
| `env_vars` | Allowlisted settings such as the dataset, simulation clock and Vertex endpoint ID. Shell settings take precedence over local `.env` defaults when the deployer reads configuration. |

The bundle excludes local environment files, credentials, Terraform state, training data, model artifacts and evaluation results. The runtime authenticates with its service account and calls the existing Vertex AI endpoint for predictions. It runs with evaluation diagnostics disabled. [SDK configuration](https://docs.cloud.google.com/gemini/platform/scale/runtime/deploy-an-agent)

## Validate and create the runtime

Match `GOOGLE_CLOUD_PROJECT` and `GCP_REGION` in the local environment to `project_id` and `region` in Terraform. The CLI deploys `ops-intelligence-agent-v2` using the provisioned service account and staging bucket. The default sizing is zero to one instance, 1 vCPU, 2 GiB of memory and concurrency of 2.

### Terraform and the deployer identity

The deployer's ADC need permission to list and create runtimes, attach the runtime service account, and upload the bundle to the staging prefix. Set `agent_deployer_member` in `terraform/terraform.tfvars` if Terraform should grant the last two permissions to your user or CI service account. [Runtime setup](https://docs.cloud.google.com/gemini/platform/build/runtime/setup)

```hcl
agent_deployer_member = "user:your-email@example.com"
```

From the repository root in PowerShell, use your normal Terraform workflow to preview and apply the IAM changes.

```powershell
terraform -chdir=terraform init
terraform -chdir=terraform plan
terraform -chdir=terraform apply
```

### Identity separation

| Path | Who invokes the agent | Who accesses backend data |
|---|---|---|
| Local ADK Web | The local operator | Local Application Default Credentials (ADC) |
| Remote smoke-test CLI | The caller's local ADC | The `ops-agent-runtime` service account |
| Gemini Enterprise | A signed-in user through the configured Discovery Engine service agent grant | The same `ops-agent-runtime` service account |

The runtime identity reads BigQuery and Cloud Storage and calls Vertex AI. It has a Firestore role, while the managed application omits the incident tool and guards the write path. Enterprise users share the runtime's backend permissions. Per-user data entitlements would require a separate authorization design. ML training uses its own `ops-ml-training` account. [IAM details](architecture.md#identity-sessions-and-observability)

### Deploy to Agent Runtime

The optional dry run validates local configuration, package paths and serialization. Check the printed project, runtime identity, data clock and model settings before creating the runtime. IAM and service connectivity are checked in the cloud.

```powershell
uv run --locked python -m deployment.deploy --dry-run
```

After the IAM changes are in place and the deployment principal has Application Default Credentials, create the runtime.

```powershell
uv run --locked python -m deployment.deploy --create
```

Creation stops if `AGENT_ENGINE_ID` is set or an existing runtime has the target display name. On success, the command prints the runtime resource name and ID.

![Agent Runtime deployments table showing the ADK deployment, region and enabled telemetry](screenshots/10-agent-runtime-deployment.png)

_The managed ADK deployment is listed in `europe-west1` with telemetry enabled._

### Register the deployed agent in Gemini Enterprise

To register across projects, set `gemini_enterprise_project_number` in the ignored `terraform/terraform.tfvars` file to the numeric project number of your Gemini Enterprise app. Terraform derives that app's Discovery Engine service agent and grants it access in the runtime project. Leave the input unset when the cross-project grant is unnecessary. If you already manage the sandbox binding in Terraform, set the input before planning to retain that binding. Then open the Gemini Enterprise app in the other project, choose **Custom agent via Agent Runtime**, and enter the full runtime resource name printed by the CLI. [Cross-project setup](https://docs.cloud.google.com/gemini/enterprise/docs/configure-cross-project-adk-agents)

![Gemini Enterprise agent details showing the read-only description and linked Agent Runtime reasoning engine](screenshots/12-gemini-enterprise-registration.png)

_The Enterprise agent points to the existing Agent Runtime reasoning engine._

### Update the existing runtime

Set `AGENT_ENGINE_ID` in the local `.env` to the runtime ID printed at creation. Use `--update` to upload the app package and explicitly send the allowlisted runtime environment variables. Existing model, inference and integration settings take precedence over local defaults. Missing settings are restored from the deployment configuration. Every update enforces read-only mode and keeps the existing runtime service account and sizing.

```powershell
uv run --locked python -m deployment.deploy --update
```

For the runbook diagnostic, repeat the [payment degradation policy question](#smoke-test-3--cloud-storage-runbook-retrieval) after the update completes. If retrieval fails, open Logs Explorer in the project that hosts your runtime, select a time range that includes the request, and run:

```text
resource.type="aiplatform.googleapis.com/ReasoningEngine"
resource.labels.reasoning_engine_id="YOUR_RUNTIME_ID"
SEARCH("Runbook")
```

Use the ID printed by the deployment CLI for `YOUR_RUNTIME_ID`. In a matching `Runbook retrieval failed` entry, inspect `step`, `error_type`, and `status_code`. When supplied, `api_reason`, `caller` and `storage_request_id` help identify the failed request. The recorded denial was a 403. These logs did not establish its cause.

The read-only sandbox allows a packaged policy snapshot when Cloud Storage returns `403 Forbidden`. The answer labels the snapshot and cites its runbook version, and session evidence records a `bundle://data/runbooks/…` source. The Storage diagnostic still appears in the logs even when the snapshot supplies a grounded answer. Refresh the snapshot by updating the versioned runbook in the repository and redeploying. Evaluation and write-enabled local operation continue to read policy from Cloud Storage.

## Observability and evaluation

Use **logs** for errors, **traces** for model and tool calls, **metrics** for performance over time, and **managed sessions** for conversation state. A trace can show that BigQuery completed even when the answer omitted a count. The benchmark scores the delivered answer against the question and its reference. [Benchmark guide](agent-evaluation-runbook.md)

The CLI enables ADK telemetry on create and update without setting the content-capture flag. Terraform enables the Telemetry API and grants Telemetry Writer to the runtime account. Apply those infrastructure settings before updating the runtime. [Tracing setup](https://docs.cloud.google.com/gemini/platform/scale/runtime/tracing)

For a preview follow-up, open **Gemini platform → Deployments → ops-intelligence-agent-v2 → Traces → Session view** in the Ops project. Check whether both turns share a session and whether the first turn called `query_ops_data`.

![Cloud trace graph branching from the agent invocation to Gemini generation and operational tool spans](screenshots/11b-cloud-agent-trace-graph-view.png)

## Verify remote execution and managed session persistence

`AdkApp` uses the SDK's default managed session service on Agent Runtime. A session stores conversation events and application state, including the evidence registry, last observation and validation result. The CLI's `--user-id` labels the session owner. ADC authenticates the request. [Session state fields](agent-grounding.md#where-evidence-lives-in-adk-state) · [Managed sessions](https://docs.cloud.google.com/gemini/platform/scale/sessions/manage-with-adk)

### Two-process smoke test

From the repository root, use local ADC and set `AGENT_ENGINE_ID` in `.env`. A numeric runtime ID is resolved using `GOOGLE_CLOUD_PROJECT` and `GCP_REGION`. To override it, add `--runtime 'projects/PROJECT/locations/REGION/reasoningEngines/ID'` to each invocation.

```powershell
$smokeUser = 'ops-agent-smoke'
$session = uv run --locked python -m scripts.remote_smoke_test --user-id $smokeUser create

uv run --locked python -m scripts.remote_smoke_test --user-id $smokeUser --session-id $session `
  --message 'Give me the latest hourly transaction count and failed transaction count for Northern European card payments.'

uv run --locked python -m scripts.remote_smoke_test --user-id $smokeUser --session-id $session `
  --message 'How many of those transactions succeeded?'

uv run --locked python -m scripts.remote_smoke_test --user-id $smokeUser inspect $session
```

Each message starts a new Python process. The follow-up should recover the original scope, cite its evidence, and return total minus failed transactions. The inspection should show both turns and the saved evidence state. Use `list` with the same user ID to recover an existing session ID.

## Gemini Enterprise smoke-test results

These checks ran in the Gemini Enterprise app preview against the agent hosted in a separate Google Cloud project. The responses came from a fixed hour of synthetic card payment activity. The policy questions use the [Payment Degradation Runbook (RB-001)](../data/runbooks/payment-degradation.md), which defines P1 as the demo's highest severity.

### Smoke test 1 — Operational data retrieval

> What was the failure rate for Northern European card payments during the latest hour? Include transaction counts, failed transactions and the historical baseline.

**Passed.** The agent returned the requested counts, rate, and baseline for **Northern Europe · Card** from `ops_live`. It included an evidence citation for the observation window **2026-10-31 03:00–04:00 UTC**.

| Metric | Returned value |
|---|---:|
| Failure rate | 16.35% |
| Transactions | 208 |
| Failed transactions | 34 |
| Baseline failure rate | 2.59% |

### Smoke test 2 — Managed conversational state

In the same preview conversation, the user asked:

> How many of those transactions succeeded?

**Passed on retest.** The recorded manual retest reported **174 successful transactions**, matching 208 total minus 34 failed. The published record is this smoke-test summary.

The initial preview attempt returned:

> **Validation note:** Some claims could not be verified.
>
> No verified evidence matched the request.

The cause of the initial failure remains unverified.

### Smoke test 3 — Cloud Storage runbook retrieval

Start a fresh preview conversation and ask:

> Retrieve runbook RB-001 and list the conditions in section 3.4 for declaring a P1 payment degradation incident.

The Storage test passes when the response lists the conditions and cites live RB-001 evidence. An answer labeled **deployment snapshot** confirms the sandbox fallback works and leaves live Storage access unverified for that request. Use the [runbook log query](#update-the-existing-runtime) to check the Storage result.

**Deployment snapshot fallback passed.** The preview returned all four P1 conditions and cited section 3.4 of the packaged Payment Degradation Runbook, version 1.0. It explained that P1 takes precedence when all conditions are met. This response used the packaged snapshot. Live Cloud Storage retrieval remains unresolved.

### Smoke test 4 — Policy-grounded escalation recommendation

> Using the latest complete hour of Northern European card payment activity and runbook RB-001, should we escalate to P1, investigate further, or continue monitoring? Explain which P1 conditions were met and cite the metrics and runbook. Do not create an incident.

**Passed.** The preview recommended **escalation to P1** for Northern European card payments from **03:00 to 04:00 UTC on October 31, 2026**. It marked all four P1 conditions as met. BigQuery reported 208 transactions, 34 failures, a 16.35% failure rate, and a rate 6.32 times the historical baseline. The agent also cited the consecutive 15-minute window evidence supporting sustained degradation.

The recommendation cited both the BigQuery observation and the packaged Payment Degradation Runbook, version 1.0.

## Pause or retire the sandbox

**Pause to save money.** In the Ops project, undeploy unused models from the Vertex AI endpoint. If another model stays online, verify that it receives the intended traffic. The registered models and endpoint stay available for redeployment. The agent can still answer metrics and policy questions. Forecasts resume once a model is serving again. [Undeploy a model](https://docs.cloud.google.com/gemini-enterprise-agent-platform/machine-learning/predictions/undeploy-model)

**Retire the sandbox.**

1. Save any approved session evidence, evaluation results, frozen data or inputs needed to reproduce it, and model artifacts you want to keep.
2. Remove the Gemini Enterprise registration in the app project, then delete the agent in **Deployments** in the Ops project. Remove the cross-project IAM grant if nothing else uses it. [Remove the registration](https://docs.cloud.google.com/gemini/enterprise/docs/register-and-manage-an-adk-agent#delete-an-adk-agent) · [Delete the runtime](https://docs.cloud.google.com/gemini/platform/scale/runtime/manage-deployed-agents#delete-a-deployed-agent)
3. For a dedicated sandbox, preview teardown with `terraform -chdir=terraform plan -destroy`. Check the target project and planned removals. Check for remaining resources, including model deployments and stored artifacts. The Terraform settings retain Firestore and enabled APIs and protect nonempty buckets and datasets. [Terraform lifecycle settings](../terraform/main.tf)

Keep the budget active while retained resources can incur charges. [Cost drivers and budget controls](costs-and-decisions.md)
