# Predictive ML training and serving workflow

The forecast answers “Which payment segments should we pay attention to over the next 30 minutes?” A segment is a region and payment channel, such as Northern European card payments. XGBoost learns from historical windows and assigns a risk score to current observations. The prediction tool applies an alert cutoff and returns the result to the agent. Actual escalation still depends on observed metrics and runbook conditions. [Model trade-off](predictive-model-results.md) · [Train and serve the model](#reproduce-training-and-serving)

## Predictive ML lifecycle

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
    subgraph Offline["Offline training and selection"]
        direction LR
        History["BigQuery snapshot<br/>Features, labels, splits"]
        Train["Vertex AI training<br/>XGBoost v1 and v2"]
        Compare["Select on validation<br/>Test fixed cutoffs"]
        Registry["Model Registry<br/>v2 serving copy"]

        History --> Train --> Compare --> Registry
    end

    subgraph Online["Online prediction"]
        direction LR
        Live["BigQuery ops_live<br/>Latest eligible features"]
        Endpoint["Vertex AI endpoint<br/>30-minute risk score"]
        Alert["Prediction tool or CLI<br/>Apply the v2 cutoff"]

        Live --> Endpoint --> Alert
    end

    Offline -->|"Deploy selected v2"| Online

    style Offline fill:#f8fafc,stroke:#94a3b8,color:#1e293b
    style Online fill:#f8fafc,stroke:#94a3b8,color:#1e293b

    classDef data fill:#dcfce7,stroke:#15803d,color:#14532d,stroke-width:1.5px
    class History,Live data
    classDef process fill:#ede9fe,stroke:#6d28d9,color:#2e1065,stroke-width:1.5px
    class Train,Registry,Endpoint process
    classDef check fill:#fef3c7,stroke:#b45309,color:#78350f,stroke-width:1.5px
    class Compare,Alert check
```

Both paths use the same BigQuery feature definitions. The custom jobs consume train and validation CSVs staged in Cloud Storage. The offline comparison loads the saved models and selects the cutoffs before checking the test split. For online prediction, the tool or Python CLI reads the feature row from BigQuery, sends the ordered values to the configured endpoint and applies the cutoff to the returned score. This requires an active model deployment at the endpoint. [Model comparison](predictive-model-results.md)

## Synthetic payments and baselines

The recorded defaults generate 400,000 synthetic payments with seed 42 over October 1–30, 2026 UTC. The generator assigns transaction times, regions, channels and outcomes, then injects scheduled changes to latency or failure probability for selected segments and intervals. It writes `transactions.parquet` and `anomaly_manifest.json`. A separate simulator appends normal, degradation or recovery batches to the operational timeline. The fixed historical snapshot excludes those later batches. [Generator](../data/generate_data.py) · [Simulator](../data/simulate_event.py)

![BigQuery preview showing synthetic transaction timestamps, payment channels, latency and failure flags](screenshots/01-bigquery-transactions.png)

_The partitioned `ops_live.transactions` table contains the synthetic payment rows used to build the aggregates._

BigQuery aggregates transactions into 15-minute and daily windows by region and channel. The historical baseline uses the preceding seven UTC dates, excluding the current date. Failure rate is total failures divided by total transactions. Baseline latency is weighted by transaction count. The ML view requires seven complete baseline days and four complete windows for trailing-hour features. The label is calculated from later transaction outcomes. The generator's anomaly schedule and the runbook's escalation policy serve different purposes from that training label. [Baselines](../data/sql/baseline_metrics.sql) · [Features](../data/sql/ml_features.sql) · [Target and split rules](../data/sql/ml_training.sql)

## What one example looks like

Suppose the clock reads **10:00 UTC**. From 09:45 to 10:00, 2 of 100 payments failed and average latency was 220 ms, twice the historical baseline. The transaction count, failure rate, and slowdown are **features**, or clues the model can use at 10:00.

Now fast-forward. Across the next two 15-minute windows, 5 of 80 payments failed. That meets our lab's incident definition: at least 30 transactions, at least 3 failures, and at least a 5% combined failure rate. The example gets a **label** of `1`. A sufficiently observed period that falls short of the incident criteria gets `0`. We skip examples when the future windows have gaps or too little traffic to judge.

Only the answer key looks past 10:00. If any future payment data slipped into the clues, the model would have information it couldn't use at prediction time. That's **data leakage**. We also use seven complete days for the historical baseline and treat an absent window as missing data.

At 10:00 in live use, we'd give those features to the saved model and get a risk score. That's **inference**. If v2 scores the segment at `0.62`, it crosses the `0.5` alert threshold and gets flagged for attention. The actual outcome becomes known only after the 30-minute window ends. During offline evaluation, we run that same inference on historical rows, then compare the scores or decisions with the labels we already have.

## Why there are three splits

| Split | Prediction dates in UTC | What we used it for |
|---|---|---|
| Training | Oct 8–21, 2026, after baseline warm-up | XGBoost learned which clues tend to precede an incident. |
| Validation | Oct 22–25, 2026 | We compared the models and chose where each score should trigger an alert. |
| Test | Oct 26–30, 2026 | We measured how those fixed choices held up on the newest data. |

The splits follow time order. Rows whose 30-minute outcome crosses into the next split are excluded. Pick the alert cutoffs on validation and leave them fixed for the test split.

## XGBoost settings

Both versions use `binary:logistic`, histogram tree building, 100 boosting rounds, depth 4, learning rate 0.1 and seed 42. The trainer fits on the training rows, monitors `aucpr` on validation and sets `scale_pos_weight` to the training ratio of negatives to positives. The separate comparison scores the saved models and selects the alert cutoffs. The trainer's default 0.5 cutoff in `metrics.json` is a different result from the validation sweep. [Trainer](../ml/train.py) · [Comparison](../ml/evaluate.py)

## What v1 and v2 changed

Both versions learn from the same training split. **V1** uses 15-minute transaction count, failure rate, average and p95 latency, plus historical failure-rate and average-latency baselines. **V2** adds trailing-hour failure rate and average latency, and two ratios that compare 15-minute failure rate and average latency with their baselines.

The trainer gives rare positive windows more weight. A score of `0.87` is uncalibrated. Calling it an 87% chance would require comparable windows at that score to meet the failure criteria about 87% of the time.

Trailing-hour average latency had the highest **gain** in v2, meaning it contributed the most on average to improvements in the fitted model's training objective when used in tree splits. Compare the models on the same windows to assess the value of the added features. [Precision, recall and alert counts](predictive-model-results.md)

## What goes where in Google Cloud

| Component | Role in this project |
|---|---|
| Artifact Registry | Stores the shared `trainer:v1` image. The job's `--model-version` selects which features to train with. |
| Cloud Storage | Holds train and validation CSVs plus each run's fitted `model.bst`, ordered feature schema and metrics. |
| Vertex AI Experiments | Records training parameters, validation scores and the model's Cloud Storage URI. |
| Model Registry and prediction endpoint | The registry links a saved model and its serving configuration. The endpoint routes requests to deployed versions of that model. |

### Which ID identifies what?

| ID | Identifies | Example in this project |
|---|---|---|
| Model ID | The registered model that groups its versions. | Use the numeric ID of `ops-incident-risk` from Model Registry. |
| Model version ID | A specific version under that registered model. | Select it by version ID or by alias such as `MODEL_ID@v2-serving-001`. |
| Endpoint ID | The prediction API resource that accepts requests. | `100001` identifies `ops-incident-risk-endpoint`. |
| Deployed model ID | A particular deployment of a model version on an endpoint. | Vertex AI assigns this ID. Look for it in `deployedModels` when you describe the endpoint. |

Registry version 3 is the positional-input copy, aliased as `v2` and `v2-serving-001`. The original v2 artifact expected embedded feature names. The export accepts the endpoint's ordered arrays and was checked for matching scores. Changing the alias alone leaves endpoint routing in place. [Serving export](../ml/export_serving_model.py) · [Canary and rollback](#canary-and-rollback-exercise)

![Vertex AI Model Registry listing three versions, including the positional v2 serving copy](screenshots/04-model-registry-versions.png)

## Reproduce training and serving

Start with the [local cloud setup](agent-deployment.md#local-cloud-backed-setup) and [frozen data](agent-evaluation-runbook.md#2a-static-regression-against-frozen-data). Run from the repository root with GNU Make, Docker, the Google Cloud CLI and ADC. The job-submission targets use `GCP_PROJECT` and `GCP_REGION` from Make. The YAML files still contain the recorded sandbox's image, service account and Cloud Storage URIs. Align those with the Make settings when changing projects or run prefixes. Use fresh output prefixes for new jobs. [Makefile](../Makefile) · [v1 job](../ml/custom-job-v1.yaml) · [v2 job](../ml/custom-job-v2.yaml)

| Step | Commands and checkpoints |
|---|---|
| 1. Prepare and export | Run `make ml-data-prepare`, then `make ml-data-export`. This builds feature views in both datasets, builds the training table from frozen history, and exports three local CSVs. |
| 2. Stage inputs and submit | Run `make ml-data-stage`. If the configured trainer image needs building, run `make ml-image-publish` to build and push it. Then run `make ml-cloud-submit-v1 ml-cloud-submit-v2`. The jobs consume train and validation CSVs and write artifacts, schemas and metrics to Cloud Storage. |
| 3. Compare | After both jobs succeed, run `make ml-cloud-download-models`, then `make ml-evaluate-validation`. Use the validation cutoffs for the [fixed-threshold test command](predictive-model-results.md#artifacts-and-reproduction). |
| 4. Register | On a fresh setup, run `make ml-cloud-register-v1` once to create the parent model. For v2, run `make ml-local-export-serving-v2`, `make ml-cloud-stage-serving-v2` and `make ml-cloud-register-serving-v2 MODEL_ID=YOUR_MODEL_ID` using the parent model ID. |
| 5. Deploy and verify | In Model Registry, move `v2` to the positional serving copy. Run `make ml-cloud-deploy-v2 MODEL_ID=YOUR_MODEL_ID VERTEX_ENDPOINT_ID=YOUR_ENDPOINT_ID`. Set `VERTEX_MODEL_ID`, `VERTEX_MODEL_VERSION=v2` and `VERTEX_ENDPOINT_ID` in `.env`. Run `make ml-cloud-predict-segment` to exercise the BigQuery-to-endpoint path. The client accepts only `v2` and checks the actual served version against that alias when metadata is available. [Manage version aliases](https://docs.cloud.google.com/gemini-enterprise-agent-platform/machine-learning/model-registry/model-alias) |

For training without a Vertex custom job, run `make ml-local-train-v1 ml-local-train-v2` after exporting the CSVs, then `make ml-evaluate-validation ARTIFACT_SOURCE=local`. Add the same `ARTIFACT_SOURCE=local` setting to `ml-evaluate-test` when testing local artifacts. Optional Vertex AI Experiments logging uses `uv run --locked python -m ml.log_experiments` with the run's `--metrics`, `--run-name`, `--model-uri`, and `--dataset-version` arguments. [Experiment logger](../ml/log_experiments.py) · [Serving export](../ml/export_serving_model.py) · [Prediction client](../ml/predict.py)

![Completed Vertex AI custom job showing v2 training arguments, trainer image and worker machine type](screenshots/03-vertex-training-job.png)

_The v2 custom training job uses `trainer:v1` with staged training and validation inputs._

### What happens during deployment

The custom training image runs a temporary job and saves the fitted model. At deployment, Vertex AI starts Google's prebuilt XGBoost server, loads the saved model from Cloud Storage, and routes requests after the health checks pass. Provisioning can take several minutes.

![Vertex AI endpoint showing the v2 serving copy ready with full traffic and one replica](screenshots/05-prediction-endpoint.png)

### Canary and rollback exercise

A canary gets a share of requests while the stable model stays ready. In production, a small initial share gives you time to compare errors, latency and alert behavior before increasing traffic. The sandbox used a 50/50 split to exercise routing on endpoint `100001`. [Vertex AI traffic splitting](https://docs.cloud.google.com/gemini-enterprise-agent-platform/machine-learning/predictions/deploy-model-api#splitting_traffic)

| Step | Stable | Canary | Purpose |
|---|---:|---:|---|
| Stage | 100% | 0% | Start the canary while the stable deployment handles requests. |
| Split | 50% | 50% | Route requests between both deployments. |
| Promote | 0% | 100% | Send all requests to the canary. |
| Roll back | 100% | 0% | Restore the original routing while keeping both deployments in place. |

Use the **deployed model IDs** from the endpoint details. For an optional rerun, replace the placeholders below with the target project, endpoint, registered model and stable deployment IDs. Stage the candidate at 0% first. After it is healthy, replace `YOUR_CANARY_DEPLOYED_ID` with the new deployment ID and adjust the percentages to match the table. The update below rolls traffic back to stable.

```powershell
gcloud.cmd ai endpoints deploy-model YOUR_ENDPOINT_ID --project=YOUR_PROJECT_ID --region=europe-west1 `
  --model=YOUR_MODEL_ID@v2-serving-001 --display-name=incident-risk-v2-canary `
  --machine-type=n1-standard-2 --min-replica-count=1 --max-replica-count=1 `
  --traffic-split="YOUR_STABLE_DEPLOYED_ID=100,0=0"

gcloud.cmd ai endpoints update YOUR_ENDPOINT_ID --project=YOUR_PROJECT_ID --region=europe-west1 `
  --traffic-split="YOUR_STABLE_DEPLOYED_ID=100,YOUR_CANARY_DEPLOYED_ID=0"
```

Use the JSON request below to check which `deployedModelId` served one request. At a mixed split, `uv run --locked python -m ml.check_canary` sends 30 independent requests and summarizes the observed routing. Small samples can differ from the configured percentages, so this exercise checks routing and rollback mechanics.

### What a prediction request looks like

The [example request](../ml/prediction_request.json) is the default input to the canary check. It contains one synthetic observation.

V2 expects ten numerical features in the exact order recorded in the saved `feature_schema.json`. Each inner array in `instances` represents one observation for one region and payment channel at a particular time. The caller uses the region, channel, and timestamp to find the right metrics. Those identifiers and the historical label stay outside the feature array.

| Position | Feature | Example value |
|---:|---|---:|
| 1 | `transaction_count_15m` | 100 |
| 2 | `failure_rate_15m` | 0.02 |
| 3 | `avg_latency_ms_15m` | 220 |
| 4 | `p95_latency_ms_15m` | 350 |
| 5 | `baseline_failure_rate` | 0.01 |
| 6 | `baseline_avg_latency_ms` | 110 |
| 7 | `failure_rate_60m` | 0.015 |
| 8 | `avg_latency_ms_60m` | 160 |
| 9 | `failure_rate_ratio` | 2.0 |
| 10 | `latency_ratio` | 2.0 |

Save this example as `prediction.json`. Failure rates are fractions, so 2% is sent as `0.02`.

```json
{
  "instances": [[100, 0.02, 220, 350, 0.01, 110, 0.015, 160, 2.0, 2.0]]
}
```

Once v2 is deployed and receiving traffic, send the file to the endpoint with the [Google Cloud CLI prediction command](https://docs.cloud.google.com/sdk/gcloud/reference/ai/endpoints/predict).

```powershell
gcloud.cmd ai endpoints predict YOUR_ENDPOINT_ID --project=YOUR_PROJECT_ID --region=europe-west1 --json-request=prediction.json
```

The endpoint returns a prediction for each row. If v2 returns a score of `0.62`, the application can flag that observation using the chosen `0.5` threshold. The score here is illustrative.

## Predict using actual BigQuery features

A manual JSON request checks whether the endpoint can turn a supplied array into a score. The BigQuery-backed path also checks whether the client can retrieve the right inputs for a real segment and time. **Training-serving consistency** means that each online input has the same definition, units, and position as the corresponding training input. For example, the trailing-hour failure rate must use total failures divided by total transactions across four complete windows in both paths.

| Path | Transactions | Shared feature calculation | How the result is used |
|---|---|---|---|
| Training | Frozen history in `ops_eval_v1` | `ml_features.sql` | `ml_training.sql` adds historical labels and split assignments for training and evaluation. |
| Serving | Operational data in `ops_live` | `ml_features.sql` | `ml/predict.py` fetches the latest complete row at or before the requested time and sends the ordered features to the endpoint. |

Using the same feature definitions reduces **training-serving skew**, where a value means one thing during training and something different during inference. Keeping `ml_features.sql` separate from `ml_training.sql` lets the live client query the feature view directly. Future incident labels belong only in the historical training and evaluation data.

From the repository root, `make ml-cloud-predict-segment` checks the full path from BigQuery features to Vertex AI scoring. To inspect just the BigQuery feature row, run `uv run --locked python -m ml.predict --region northern_europe --channel card --features-only`.

For a reproducible release, record the trainer image, dataset version, model version and artifact prefix. The saved schema preserves input order and the comparison report preserves alert cutoffs.

## Replica settings and serving costs

A replica is a running copy of the prediction server. The recorded deployment used a minimum and maximum of one replica. Production limits depend on expected traffic, latency targets and load tests. In the canary exercise, routing 0% of traffic to a model still left its minimum replica running. Undeploy unused models to release that compute. [Scaling options](https://docs.cloud.google.com/gemini-enterprise-agent-platform/machine-learning/predictions/autoscaling) · [Sandbox costs](costs-and-decisions.md#principal-cost-drivers)

## Where to find the code

| Task | Files |
|---|---|
| Build and export examples | [Feature SQL](../data/sql/ml_features.sql) · [Label and split SQL](../data/sql/ml_training.sql) · [CSV export](../data/prepare_ml_data.py) |
| Train and compare | [Trainer](../ml/train.py) · [Model comparison](../ml/evaluate.py) · [Experiment logging](../ml/log_experiments.py) |
| Serve and verify | [Serving export](../ml/export_serving_model.py) · [Prediction client](../ml/predict.py) · [Make targets](../Makefile) |
