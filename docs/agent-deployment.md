# Agent Runtime deployment and Gemini Enterprise integration

Use this guide to run the agent against your own synthetic data on Google Cloud or to give Gemini Enterprise users access to the managed investigation profile. The local interface and managed deployment share the same agent. The managed application gives recommendations, while the write-enabled local profile adds an incident proposal and approval flow. [Architecture and access boundaries](architecture.md)

For a walkthrough of what the managed demo actually returned, start with the [preview results](#gemini-enterprise-smoke-test-results).

## Local cloud-backed setup

1. **Configure the workstation.** From the repository root, install the locked Python 3.12 environment. The cloud workflow also uses Google Cloud CLI and Terraform. Managed ML training adds GNU Make and Docker. Set the project, locations, BigQuery dataset and bucket in the local `.env`. CLI sign-in covers `gcloud` and `bq`; Application Default Credentials (ADC) cover the Python clients and Terraform Google provider.

   ```powershell
   uv sync --locked
   if (-not (Test-Path .env)) { Copy-Item .env.example .env }
   gcloud.cmd auth login
   gcloud.cmd auth application-default login
   ```

2. **Provision the sandbox.** Copy the [Terraform sample](../terraform/terraform.tfvars.example) to `terraform/terraform.tfvars` and set your project, billing and optional deployer values. Use the [Terraform workflow](#terraform-and-the-deployer-identity) to review and apply the plan. Terraform enables APIs and provisions the BigQuery datasets, private bucket, Artifact Registry repository, Firestore database, empty prediction endpoint, IAM and billing budget. Model jobs, deployed model versions, Agent Runtime and Gemini Enterprise registration have separate entry points. When using a different project, set the deployment project and region in `.env` and align the [Make variables](../Makefile) and [training job definitions](../ml/) with that project. Configure the optional Discovery Engine binding only when registering a cross-project app.

3. **Load data and policy.** Set `BQ_DATASET=ops_live`. Replace `YOUR_ARTIFACTS_BUCKET` with the bucket name without the `gs://` prefix. The default load uses `WRITE_EMPTY`. Create the [frozen snapshot](agent-evaluation-runbook.md#2a-static-regression-against-frozen-data) before appending any simulation batches when reproducing the benchmark or training data.

   ```powershell
   uv run --locked python -m data.generate_data
   uv run --locked python -m data.load_bigquery
   uv run --locked python -m data.deploy_views --dataset ops_live
   $ArtifactsBucket = 'YOUR_ARTIFACTS_BUCKET'
   gcloud.cmd storage cp --no-clobber data/runbooks/payment-degradation.md data/runbooks/predictive-risk.md `
     data/runbooks/incident-management.md "gs://$ArtifactsBucket/runbooks/"
   ```

4. **Run ADK Web.** Set `OPS_READ_ONLY=1` in PowerShell (`$env:OPS_READ_ONLY = '1'`) for a read-only local run. Then run `uv run --locked adk web .` and select `agent`.

### Try a payment metrics question

> In the latest complete hour, how many Northern European card payments failed, and how did the failure rate compare with the historical baseline?

This question only needs BigQuery. When the question gives no timestamp, the demo uses `OPS_AS_OF` as its clock. By default, that clock is midnight UTC at the start of October 31, 2026, so the agent looks at the final hour of October 30. The recorded Enterprise preview used **04:00 UTC on October 31** and looked at **03:00–04:00 UTC**. To reproduce that later window locally, load the degraded batch and set `OPS_AS_OF` to the end of that hour before starting ADK Web. [Load the degraded batch](agent-evaluation-runbook.md#measure-the-degraded-window)

For forecast questions, deploy the model and set `VERTEX_ENDPOINT_ID`, `VERTEX_MODEL_ID`, and `VERTEX_MODEL_VERSION=v2` in `.env`. [Training and serving workflow](predictive-ml-workflow.md#reproduce-training-and-serving)

## Why Agent Runtime instead of Cloud Run?

Agent Runtime hosts the ADK agent and persists conversations in managed sessions. The project uses it because Gemini Enterprise can register the deployed ADK agent directly. Cloud Run is a general-purpose host that gives the application more control over the container and session backend. [Agent Runtime quickstart](https://docs.cloud.google.com/gemini/platform/build/runtime/quickstart-adk) · [ADK on Cloud Run](https://adk.dev/deploy/cloud-run/)

## Deployment method

The Python deployment script wraps the existing Google Agent Development Kit (ADK) agent in an `AdkApp` and sends it to Agent Runtime with its dependencies and configuration. This lets the project run the same agent locally and on the managed service. [Deployment script](../deployment/deploy.py)

## What gets deployed

The deployment packages the files and configuration the agent needs at runtime.

| Stage | What happens |
|---|---|
| Local repository | Select the ADK application in `agent/`, the required prediction utilities and their local modules, and the three approved Markdown runbook snapshots in `data/runbooks/`. Specify the runtime dependencies and pass only allowlisted, non-secret environment settings. |
| Cloud Storage staging | The Python SDK stages the application bundle and dependency specification in the configured Cloud Storage bucket. |
| Google-managed build | Google installs the declared dependencies and prepares the application container. |
| Deployed Agent Runtime | The agent is available through authenticated APIs and uses managed sessions to persist conversation state. |

The deployed agent calls the existing Vertex AI prediction endpoint remotely. Vertex AI serves the trained XGBoost model, so the agent bundle needs only the client code that calls the endpoint.

Exclude training datasets, local model artifacts, evaluation results, Terraform state, credentials, local environment files and development-only diagnostics from the bundle. The deployed agent uses its runtime identity to access Google Cloud services.

The SDK flow is described in the [ADK Runtime quickstart](https://docs.cloud.google.com/gemini/platform/build/runtime/quickstart-adk#deploy_an_agent).

## SDK inputs and environment variables

The `deployment/deploy.py` script passes three inputs to the SDK when deploying the `AdkApp`.

| SDK input | What we pass |
|---|---|
| `requirements` | `deployment/requirements.txt`, which pins the third-party dependencies Google installs during the build. |
| `extra_packages` | The allowlisted local files, including the ADK application, `ml/predict.py` and the Python modules it needs from `data/`. |
| `env_vars` | An explicit mapping of non-secret runtime settings, such as the BigQuery dataset and Vertex AI endpoint ID. |

Call `load_dotenv()` at the start of the local deployment script, before reading settings, creating the SDK client or importing agent modules that read settings during import. A local `.env` can supply defaults. Variables set in the shell or CI take precedence. The SDK forwards only the allowlisted values to Agent Runtime, where the application reads them through `os.environ`. Keep the `.env` file out of the bundle and use the runtime identity for Google Cloud access.

For example, the deployer reads `VERTEX_ENDPOINT_ID` from the local environment, sets `BQ_DATASET=ops_live` and `OPS_AS_OF=2026-10-31T04:00:00Z` itself, then writes those values into `env_vars`. The SDK client receives the target project as a separate argument. The runtime supplies project identity and ADC. `GOOGLE_CLOUD_PROJECT` and `GOOGLE_APPLICATION_CREDENTIALS` are outside the environment allowlist. [Deployment configuration and allowlist](../deployment/deploy.py)

See the [Google Cloud deployment guide](https://docs.cloud.google.com/gemini/platform/scale/runtime/deploy-an-agent) for the SDK configuration options.

## Validate and create the runtime

The CLI deploys `ops-intelligence-agent-v2` to the project and region set by `GOOGLE_CLOUD_PROJECT` and `GCP_REGION` in the local environment. Match these values to `project_id` and `region` in your Terraform inputs. It reuses the existing runtime service account and private artifacts bucket. It requests zero to one instance, 1 vCPU, 2 GiB of memory and concurrency of 2. Gemini keeps the model and inference location from the existing environment. The deployed agent uses live BigQuery data at the configured clock, disables evaluation diagnostics and omits the incident creation tool. The Firestore write path also enforces read-only mode.

### Terraform and the deployer identity

Terraform uses the optional `agent_deployer_member` to identify who runs `deploy.py` with Application Default Credentials. That identity may be your Google account or a CI service account. When set, Terraform grants it permission to attach the runtime service account and upload the bundle to the staging prefix. The deployer also needs permission to list and create Agent Runtime resources. Omit the variable if the deployer already has the required access through existing IAM grants.

The runtime service account receives managed-session access independently. Google manages the same-project Vertex AI service agents and their default role grants. [Runtime setup](https://docs.cloud.google.com/gemini/platform/build/runtime/setup)

If Terraform should manage the deployer grants, add the deploying principal to your existing `terraform/terraform.tfvars`:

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

| Identity | Responsibility |
|---|---|
| Enterprise user | Signs in to Gemini Enterprise and invokes the registered agent. |
| Discovery Engine service agent | Connects Gemini Enterprise to the deployed agent through the configured cross-project IAM grant. |
| `ops-agent-runtime` service account | Runs the agent and accesses BigQuery, the Vertex AI prediction endpoint, and Cloud Storage runbooks. |
| `ops-ml-training` service account | Executes predictive ML training jobs and accesses their inputs and outputs. |

An Enterprise user needs access to Gemini Enterprise and the agent. The runtime service account supplies access to the backend resources the agent uses. BigQuery authorizes the shared runtime account for these tool calls. Per-user BigQuery authorization would require a separate design if users have different data entitlements.

| Path | Who authenticates the request | Who reads Cloud Storage |
|---|---|---|
| Local ADK Web | The local user interacts with the locally running ADK Web app. | The local agent process uses its Application Default Credentials. |
| Remote smoke-test CLI | The CLI uses your local Application Default Credentials to call Agent Runtime. | The deployed agent uses the runtime service account. |
| Gemini Enterprise preview | Your signed-in Enterprise user invokes the agent through the app. | The deployed agent uses the same runtime service account. |

The CLI's `--user-id` labels a conversation owner for managed sessions. Google Cloud authenticates the CLI separately through Application Default Credentials.

### Deploy to Agent Runtime

The optional dry run reports the project, region, runtime service account, live dataset, simulated UTC time, Vertex endpoint and model configuration, minimum instances, incident write protection and package exclusions. It validates the SDK configuration, package paths and local serialization offline. Endpoint existence, IAM and connectivity require cloud-side verification.

```powershell
uv run python -m deployment.deploy --dry-run
```

After the IAM changes are in place and the deployment principal has Application Default Credentials, create the runtime.

```powershell
uv run python -m deployment.deploy --create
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
uv run python -m deployment.deploy --update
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

| Capability | What it tells you |
|---|---|
| Logs | What happened during execution and which errors occurred. |
| Traces | How a request progressed through model calls and tools. |
| Metrics | How request volume, performance, and reliability change over time. |
| Managed sessions | Which conversation events and application state were saved for subsequent turns. |
| Evaluation | Whether the agent's delivered behavior met the expected criteria. |

These capabilities answer complementary questions. A trace can show that `query_ops_data` completed successfully, while an evaluation can reveal that the agent omitted the retrieved transaction counts. Session inspection can then show which evidence was available when the agent answered.

![Cloud trace graph branching from the agent invocation to Gemini generation and operational tool spans](screenshots/11b-cloud-agent-trace-graph-view.png)

_The graph shows how a single managed request branches into Gemini generation, BigQuery and runbook retrieval spans._

The deployment CLI enables ADK telemetry on create and update without setting the prompt and response content-capture flag. Terraform enables the Telemetry API in the Ops project and grants Telemetry Writer to the runtime service account. Apply the Terraform changes before updating the runtime. [Agent Runtime tracing setup](https://docs.cloud.google.com/gemini/platform/scale/runtime/tracing)

To investigate the Gemini Enterprise follow-up, open **Gemini platform → Deployments → ops-intelligence-agent-v2 → Traces → Session view** in the Ops project. Compare the two preview turns to see whether they share a runtime session and whether the first turn called `query_ops_data`.

![Agent Runtime Traces page showing session, trace and span tabs and per-session latency, calls and token usage](screenshots/11c-cloud-agent-session-vs-trace-vs-span.png)

_Session view aggregates activity across a conversation. Trace and span views let you inspect individual requests and operations._

## Verify remote execution and managed session persistence

Use the Python SDK to call the deployed runtime directly for the two-process session check. Local ADK Web uses its configured session service. On Agent Runtime, `AdkApp` uses managed cloud sessions by default. This deployment leaves the SDK's session service configuration in place. [ADK Runtime quickstart](https://docs.cloud.google.com/gemini/platform/build/runtime/quickstart-adk), [Manage sessions with ADK](https://docs.cloud.google.com/gemini/platform/scale/sessions/manage-with-adk)

| Session component | Purpose |
|---|---|
| Session ID | Identifies the conversation on the deployed runtime. |
| User ID | Associates the session with a particular user identifier. |
| Events | Store conversation turns and agent execution history. |
| State | Stores application-specific data for the conversation. |
| `evidence_registry` | Stores scoped tool results, including recorded failure status and evidence IDs. |
| `last_operational_observation` | Stores the operational scope and evidence needed for relevant follow-up questions. |
| `last_grounding_validation` | Stores the latest validation result and whether fallback was used. |

The agent defines these three state fields. Google persists them as part of the managed session. The smoke test exercises continuity across client processes in one conversation. [Managed sessions overview](https://docs.cloud.google.com/gemini/platform/scale/sessions)

### Two-process smoke test

1. **Client process A** connects to the deployed runtime with an existing managed session and asks for the latest hourly total and failed transaction counts for Northern European card payments. Record the runtime resource name, user ID, session ID, and the reported counts and evidence. Exit the process after the turn completes.
2. **Client process B** starts separately, reconnects to the same runtime, and uses the same user and session IDs. Send only the follow-up question, “How many of those transactions succeeded?” Leave the scope and counts out of the follow-up so the client supplies no conversation state.
3. **Pass criteria.** The first turn returns grounded transaction counts from the remote agent. The second turn resolves the original scope, cites the original evidence, and reports total transactions minus failed transactions. Retrieve the managed session to confirm it contains both turns and the saved evidence state.

From the repository root in PowerShell, with Application Default Credentials and `AGENT_ENGINE_ID` in the local `.env`, create a session once. Reuse an existing session ID if you already created one for this test user. For a numeric runtime ID, the CLI resolves the resource using `GOOGLE_CLOUD_PROJECT` and `GCP_REGION`. To target a specific runtime, add `--runtime 'projects/PROJECT/locations/REGION/reasoningEngines/ID'` to each invocation.

```powershell
$USER_ID = 'ops-agent-smoke'
$SESSION_ID = uv run python -m scripts.remote_smoke_test --user-id $USER_ID create
$SESSION_ID
```

Once the command prints a session ID, send the first message to verify the connection and get the hourly counts.

```powershell
uv run python -m scripts.remote_smoke_test `
  --user-id $USER_ID `
  --session-id $SESSION_ID `
  --message "Give me the latest hourly transaction count and failed transaction count for Northern European card payments."
```

After the agent returns both counts, send the follow-up in a separate Python process with the same IDs.

```powershell
uv run python -m scripts.remote_smoke_test `
  --user-id $USER_ID `
  --session-id $SESSION_ID `
  --message "How many of those transactions succeeded?"
```

Inspect the session to verify that both turns and their evidence were saved.

```powershell
uv run python -m scripts.remote_smoke_test --user-id $USER_ID inspect $SESSION_ID
```

The `inspect` command prints the available application state fields and event summaries. Use `list` with the same `--user-id` to recover a session ID.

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

1. **Pause prediction serving first when saving cost.** In the Ops project, review the endpoint's deployed model IDs and current traffic allocation. Undeploy the unused replicas. If another deployment must stay online, review its replacement traffic split. This preserves the registered model, artifacts and endpoint, and the agent can still answer metrics and policy questions while the forecast is unavailable. [Undeploy a model](https://docs.cloud.google.com/gemini-enterprise-agent-platform/machine-learning/predictions/undeploy-model)
2. **For retirement, remove the Enterprise registration before deleting the runtime.** In the app project, confirm the specific agent registration and any consumers. In the Ops project, preserve any approved session evidence needed for records or debugging, then delete the runtime through **Deployments**. Review child sessions before forcing deletion. Remove the cross-project IAM binding through reviewed Terraform changes if the integration is retired and the binding has no other consumers. [Remove a Gemini Enterprise registration](https://docs.cloud.google.com/gemini/enterprise/docs/register-and-manage-an-adk-agent#delete-an-adk-agent) · [Delete a deployed runtime](https://docs.cloud.google.com/gemini/platform/scale/runtime/manage-deployed-agents#delete-a-deployed-agent)
3. **Review and preserve dependencies.** Keep approved evaluation results, the frozen data or its reproducible inputs, and any model artifacts you need. Inventory registry versions and experiments, the trainer image, versioned bucket objects including staging packages, BigQuery tables and views, and Firestore records. Remove only assets specific to the retired sandbox after checking consumers and retention needs.
4. **Preview infrastructure teardown only for a dedicated sandbox.** Run `terraform -chdir=terraform plan -destroy` from the repository root and verify the project and every planned removal before proceeding. The configuration preserves enabled APIs, abandons the Firestore database and protects nonempty buckets and datasets from forced deletion. The plan covers resources in Terraform state. Recheck resources created by the deployer, model commands and app configuration separately, including resources that can still incur charges. [Terraform lifecycle settings](../terraform/main.tf) · [Destroy planning](https://developer.hashicorp.com/terraform/cli/commands/plan#planning-modes)

Keep the budget active while retained resources can incur charges. [Cost drivers and budget controls](costs-and-decisions.md)
