# Predictive ML training and serving workflow

This project uses machine learning to flag payment segments at risk of an incident in the next 30 minutes. A segment is a region and payment channel, such as Northern Europe card payments. The model learns from historical examples and outputs a risk score. An alert threshold turns that score into a decision about whether to flag the segment.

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

We kept the splits in date order to imitate real use: learn from the past, then predict what happens later. Rows whose 30-minute answer window would cross into the next split were excluded. Validation matters because each decision we make using a dataset makes that dataset less useful as an independent final check. We chose the cutoffs on validation and froze them before opening the test split.

## XGBoost settings

Both versions use `binary:logistic`, histogram tree building, 100 boosting rounds, depth 4, learning rate 0.1 and seed 42. The trainer fits on the training rows, monitors `aucpr` on validation and sets `scale_pos_weight` to the training ratio of negatives to positives. The separate comparison scores the saved models and selects the alert cutoffs. The trainer's default 0.5 cutoff in `metrics.json` is a different result from the validation sweep. [Trainer](../ml/train.py) · [Comparison](../ml/evaluate.py)

## What v1 and v2 changed

Both versions learn from the same training split. **V1** uses 15-minute transaction count, failure rate, average and p95 latency, plus historical failure-rate and average-latency baselines. **V2** adds trailing-hour failure rate and average latency, and two ratios that compare 15-minute failure rate and average latency with their baselines.

The trainer gives rare incident examples extra weight so they're heard during training. A score of `0.87` still means **risk score 0.87**. Calling it an 87% chance would require calibration evidence showing that incidents actually happened about 87% of the time among comparable examples with that score.

The evaluator also reports **feature importance by gain**. Gain reflects how much using a feature in a tree split improved the training objective on average. For v2, the trailing-hour average latency had the highest gain in the saved comparison. That tells us what the fitted model relied on. To judge whether the extra features added value, compare v1 and v2 on the same evaluation rows. A high gain for latency does not establish that latency caused the incidents.

## Which metrics matter for an alert?

- **Recall** answers “Of the real incidents, how many did we catch?” Look here when missed incidents are costly.
- **Precision** answers “Of the alerts we raised, how many were real incidents?” Look here when false alerts consume on-call time.
- **False positives and false negatives** put that trade-off in concrete counts: false alarms and missed incidents.
- **F1** combines precision and recall into one score. We used it to pick a cutoff from the validation grid for each model, which gave **0.4 for v1** and **0.5 for v2**.
- **Average precision** tells us how well the scores rank incidents across cutoffs. The no-skill baseline is the share of observations that are incidents.

Accuracy is easy to misread here. On the held-out split, only 116 of 2,224 observations were incidents. A model that never alerted would be about 94.8% accurate and catch zero incidents.

At the chosen cutoffs, **v2 raised 129 false alarms versus 407 for v1, and caught 81 incidents versus 87**. V2 had higher F1 at those cutoffs, while v1 had slightly higher average precision on the test set. What matters operationally is whether 278 fewer false alarms justify six more missed incidents. See the [full evaluation record](predictive-model-results.md).

## What goes where in Google Cloud

Follow one training run from code to a potential live prediction.

| Component | What it holds or does in this project |
|---|---|
| Artifact Registry | Stores the **trainer image**, a Docker package of the training code and dependencies. Both Vertex AI jobs use `trainer:v1`. Here, the image tag identifies the trainer software, while `--model-version` selects which features to train with. |
| Cloud Storage | Stores the train and validation CSVs used by the cloud jobs, plus each run's output files. The fitted `model.bst`, feature schema, and metrics live under that run's GCS prefix. |
| Vertex AI Experiments | Records what was tried and how it scored. The logger copies parameters and validation metrics from the saved training report and records the model's GCS URI for reference. |
| Vertex AI Model Registry | Catalogs models and their managed versions. Registering a model gives the chosen artifact an identity that can be used for deployment. |
| Vertex AI prediction endpoint | Serves a deployed model. In live use, a caller would send the current payment features and receive a score from the model loaded by the endpoint. |

The comparison in this guide loads the downloaded models directly and runs inference locally. The registry and endpoint describe where a selected model fits into the serving architecture. Training, logging an experiment, registering a model, and deploying it are separate actions.

### Three terms used in serving

| Term | What it practically represents |
|---|---|
| Registered model | A managed entry in Model Registry that associates a trained model artifact with its serving configuration, such as the container that can load it. |
| Endpoint | An authenticated API address that accepts prediction requests. |
| Deployed model | A model version loaded onto serving infrastructure and associated with an endpoint. It handles prediction requests routed to it. |

The recorded workflow registered v1 and v2, prepared a positional-input serving copy and exercised online serving and canary routing. A registered version can be kept for later use after the serving replica is undeployed. [Serving targets](../Makefile) · [Canary exercise](#canary-and-rollback-exercise)

![Vertex AI Model Registry listing three versions, including the positional v2 serving copy](screenshots/04-model-registry-versions.png)

_Registry version 3 is the positional-input serving copy and carries both the `v2` and `v2-serving-001` aliases._

### Which ID identifies what?

| ID | Identifies | Example in this project |
|---|---|---|
| Model ID | The registered model that groups its versions. | Use the numeric ID of `ops-incident-risk` from Model Registry. |
| Model version ID | A specific version under that registered model. | Select it by version ID or by alias such as `MODEL_ID@v2-serving-001`. |
| Endpoint ID | The prediction API resource that accepts requests. | `100001` identifies `ops-incident-risk-endpoint`. |
| Deployed model ID | A particular deployment of a model version on an endpoint. | Vertex AI assigns this ID. Look for it in `deployedModels` when you describe the endpoint. |

When deploying, we use the endpoint ID to choose **where** to serve and the model version to choose **what** to serve. Once deployed, traffic percentages are keyed by **deployed model ID** within that endpoint. That matters if two versions share an endpoint and you want to split traffic between them.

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

### Training versus prediction containers

| | Custom training container | Google's prebuilt prediction container |
|---|---|---|
| Contains | Our training code and its libraries | An inference server program and the libraries it needs |
| Input | Historical training and validation data | Numerical features for a payment segment |
| Output | A fitted model file (`model.bst`) and training metadata | An incident-risk score for each prediction request |
| How it runs | A temporary job that exits after writing artifacts | A running program that listens for prediction requests while deployed |
| Maintained by | This project | Google |
| Image stored in | Our Artifact Registry repository | Google's container repository |

Here, **server** means a program that listens for requests and sends back responses. The prediction image packages that program. When Vertex AI starts the container on a machine, the program loads our trained model, waits for a request, scores the incoming features, and returns the result. The endpoint is the API address the caller uses to reach it. In our offline comparison, `evaluate.py` did the scoring directly from a CSV and then exited.

### What happens during deployment

Like a managed training job, deployment starts by allocating a machine. In this case, Vertex AI configures it to serve predictions.

1. Vertex AI provisions the requested serving machine and pulls Google's XGBoost prediction image.
2. The container starts its prediction server and loads our existing `model.bst` from Cloud Storage.
3. Vertex AI checks that the server is ready and healthy before routing endpoint traffic to it.

Provisioning, pulling the image, loading the model, and passing the checks can take several minutes or longer. The model's fitted trees stay the same throughout. Deployment just makes the saved model available to score requests.

![Vertex AI endpoint showing the v2 serving copy ready with full traffic and one replica](screenshots/05-prediction-endpoint.png)

_In this recorded deployment, registry version 3 receives 100% of endpoint traffic and runs with one replica._

### Model deployment strategies

| Strategy | What happens during the release | Main trade-off |
|---|---|---|
| Direct replacement | Send all production traffic to the new model in one switch. | Simple to operate, but a regression can affect every request immediately. |
| Canary deployment | Send a small share of production traffic to the candidate while the current model serves the rest. Increase the candidate's share as evidence supports it. | Limits initial exposure, but requires enough traffic and monitoring to judge the result. |
| Blue-green deployment | Keep the current and candidate serving environments ready, then switch traffic between them. | The previous environment is available for a fast rollback, at the cost of running both during the transition. |
| Shadow deployment | Send copies of production requests to the candidate while the current model supplies the user-facing response. | Lets you observe the candidate without changing user responses. It requires request mirroring or application-level integration and adds inference load. |

Vertex AI can host multiple deployed models on one endpoint and route percentages of requests by deployed model ID. That lets us adjust the split while callers keep using the same API address. A traffic split sends each request to a deployment. Shadow testing requires a separate way to copy requests. [Google Cloud traffic-splitting documentation](https://docs.cloud.google.com/gemini-enterprise-agent-platform/machine-learning/predictions/deploy-model-api#splitting_traffic)

The practical exercise focuses on **canary deployment and rollback**. Start with a small share for the candidate, such as 10%, and compare errors, latency, and alert behavior with the current model. If the candidate regresses, restore 100% of traffic to the previous healthy deployment. Keep that deployment available until the canary decision is made. The other strategies are included for context.

#### Canary and rollback exercise

We kept the stable and canary deployments on endpoint `100001` and changed the routing in this order:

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

Use the JSON request below to check which `deployedModelId` served one request. At a mixed split, `uv run --locked python -m ml.check_canary` sends 30 independent requests and summarizes the observed routing. Small samples can differ from the configured percentages.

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

**Versioning and experiment tracking** help answer a question you may have months later: “Which model produced this result, and how was it trained?” For this project, keep track of the trainer image, dataset version, model version, and run prefix. Two models can both use the v2 features and still be different fitted models from different runs. Within a run, the feature schema preserves the input order, the metrics record the training configuration and validation scores, and the comparison report records the cutoffs used for evaluation.

## Architecture takeaways

| Decision | Why it matters | What it looked like here |
|---|---|---|
| Track releases in Model Registry | A central record helps you identify which artifacts are available, approved for use, or deployed. | The original v2 artifact and the positional-input serving copy are separate registry versions, even though they use the same fitted trees. |
| Record exact versions and use aliases deliberately | Version IDs make releases reproducible. Aliases give callers a stable name that can move between versions. | The client resolves `v2` and checks the version that actually served the request. To roll back live traffic, route it to a healthy prior deployment or redeploy that version first. Moving the alias alone does not switch traffic. |
| Separate registration from deployment | Registration makes an artifact available to deploy. Deployment starts the infrastructure that can serve it. | The corrected copy had its own registry version before it appeared as a deployed model on endpoint `100001`. |
| Treat online inference as an API with an input contract | Live callers need a repeatable way to send features and receive a score. The serving container must also be able to load and score those inputs. | The endpoint accepted a positional JSON array. The original model expected embedded feature names, so we exported a serving copy and checked that it returned the same score. |
| Reuse feature definitions across training and serving | Shared calculations reduce training-serving skew. A request can succeed technically while using the wrong units or feature meanings. | Both paths use `ml_features.sql`, and the client sends the ten v2 features in schema order. |
| Size replicas for availability, throughput, and cost | A replica is a running copy of the serving process. More replicas can handle more concurrent requests and reduce dependence on any one replica, while increasing compute usage. | The deployment uses one minimum and one maximum replica. That keeps one copy ready and caps scaling at one. |
| Account for idle serving compute | A traffic split controls routing. A deployed replica can still consume compute when it receives no traffic. | After a replacement passes its smoke test, undeploy the previous model to release its replica. The registered version can stay in the registry. |

## Autoscaling and serving economics

A **replica** is a running copy of the model's serving process. Horizontal autoscaling adds or removes copies as demand changes. The minimum sets how many replicas the deployment keeps ready, and the maximum caps how far it can scale. [Vertex AI autoscaling documentation](https://docs.cloud.google.com/gemini-enterprise-agent-platform/machine-learning/predictions/autoscaling)

| Configuration | Minimum replicas | Maximum replicas | What this means in practice |
|---|---:|---:|---|
| Current lab deployment | 1 | 1 | One replica stays ready. There is no room to add replicas automatically when demand rises. |
| Example production deployment | 2 | 10 | Two replicas stay ready. Vertex AI can add capacity as demand rises, up to ten replicas, then scale back toward two. |

For a customer, a higher minimum keeps more capacity ready for bursts and reduces dependence on a single replica. It also raises the idle compute cost. A higher maximum gives the deployment room to handle heavier traffic, but additional replicas take time to start. Choose both limits using expected traffic, latency targets, and load tests.

During our canary exercise, the stable and canary deployments each had their own replica settings. Rolling back to 0% canary traffic stopped routing requests to it. Its minimum replica could still run and incur charges until we undeployed it. [Google Cloud serving pricing](https://cloud.google.com/products/gemini-enterprise-agent-platform/pricing)

### Alternatives to a continuously deployed endpoint

The managed endpoint in this project demonstrates online inference. For a production workload, start with when the result is needed, where the data already lives, and how much serving infrastructure the team wants to operate.

| Serving approach | When it fits | Practical example |
|---|---|---|
| Managed online endpoint | A caller needs a score immediately, and predictable latency matters. | A payment gateway scores each authorization for fraud before deciding whether to approve it. |
| Batch prediction | Many records can be scored together on a schedule. | Every night, score two million merchants for next-day risk and write the results to a table for the morning review. [Vertex AI batch inference](https://docs.cloud.google.com/gemini-enterprise-agent-platform/machine-learning/predictions/get-batch-predictions) |
| BigQuery ML inference | The inputs already live in BigQuery and analysts want scores as part of a SQL workflow. | An operations dashboard uses `ML.PREDICT` with a supported model to add risk scores to a report alongside hourly payment metrics. [BigQuery feature serving](https://docs.cloud.google.com/bigquery/docs/feature-serving) |
| Cloud Run custom serving | An API gets intermittent traffic and the first request after an idle period can tolerate a cold start. | An internal agent asks for about ten forecasts a day. A small container loads the model on demand and scales to zero when idle. [Cloud Run autoscaling](https://docs.cloud.google.com/run/docs/about-instance-autoscaling) |
| GKE model serving | The team needs more control over serving software, hardware, scheduling, or networking and can operate Kubernetes. | A platform team serves several GPU models on a shared cluster and configures GPU placement and capacity for each workload. |

For our payment agent, ten scores a day may favor on-demand serving if users can tolerate startup latency. Hundreds of requests per second with strict latency targets make warm managed replicas more attractive. If the scores are only needed for a scheduled report, a batch or SQL workflow can avoid operating a live scoring API.

## How the files connect

| Step | File | What it produces or controls |
|---|---|---|
| Summarize | [`metrics_15min.sql`](../data/sql/metrics_15min.sql) and [`baseline_metrics.sql`](../data/sql/baseline_metrics.sql) | Recent payment metrics and historical norms in BigQuery. |
| Build examples | [`ml_features.sql`](../data/sql/ml_features.sql) and [`ml_training.sql`](../data/sql/ml_training.sql) | The first computes features. The second uses frozen evaluation data, attaches labels, and assigns splits. |
| Export | [`prepare_ml_data.py`](../data/prepare_ml_data.py) | Writes `train.csv`, `validation.csv`, and `test.csv` from the BigQuery training table. |
| Train | [`train.py`](../ml/train.py) | Reads train and validation CSVs and saves the fitted `model.bst`, ordered `feature_schema.json`, and training-run `metrics.json`. |
| Run remotely | [`Dockerfile`](../ml/Dockerfile), [`requirements.txt`](../ml/requirements.txt), and the [v1](../ml/custom-job-v1.yaml) and [v2](../ml/custom-job-v2.yaml) job configs | Package the same trainer for Vertex AI. The job config chooses the feature set, inputs, and artifact destination. The image tag identifies the trainer software. |
| Compare | [`evaluate.py`](../ml/evaluate.py) | Loads saved models and runs inference with features in the correct order. It sweeps cutoffs on validation, uses explicit fixed cutoffs on test, and saves a comparison JSON. |
| Record | [`log_experiments.py`](../ml/log_experiments.py) | Copies existing training-run settings and validation metrics into Vertex AI Experiments. It records the trainer's default-cutoff metrics from `metrics.json`. The chosen-cutoff and held-out comparisons are in the evaluator's separate reports. |

The [Makefile](../Makefile) runs both model comparisons on your machine. `ARTIFACT_SOURCE=cloud` selects downloaded Vertex AI models and `ARTIFACT_SOURCE=local` selects models trained locally.
