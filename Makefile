# ML runbook: docs/predictive-ml-workflow.md#reproduce-training-and-serving
.DEFAULT_GOAL := help

# Match the trainer image, input, and output URIs in ml/custom-job-*.yaml.
GCP_PROJECT ?= ops-intelligence-agent
GCP_REGION ?= europe-west1
ARTIFACT_BUCKET ?= $(GCP_PROJECT)-ops-artifacts
TRAINER_IMAGE ?= $(GCP_REGION)-docker.pkg.dev/$(GCP_PROJECT)/ops-ml/trainer:v1
CLOUD_TRAINING_URI ?= gs://$(ARTIFACT_BUCKET)/training/dataset-v1
CLOUD_V1_URI ?= gs://$(ARTIFACT_BUCKET)/models/v1/run-001
CLOUD_V2_URI ?= gs://$(ARTIFACT_BUCKET)/models/v2/run-001

# Local files. The BigQuery exporter writes to data/generated/ml.
ML_DATA_DIR ?= data/generated/ml
CLOUD_V1_OUTPUT ?= ml/artifacts/cloud-v1
CLOUD_V2_OUTPUT ?= ml/artifacts/cloud-v2
LOCAL_V1_OUTPUT ?= ml/artifacts/local-v1
LOCAL_V2_OUTPUT ?= ml/artifacts/local-v2

# The parent model ID comes from Model Registry. The endpoint ID comes from Terraform.
MODEL_ID ?= 8513802207869534208
VERTEX_ENDPOINT_ID ?= 100001
SERVING_IMAGE ?= europe-docker.pkg.dev/vertex-ai/prediction/xgboost-cpu.2-1:latest
SERVING_MODEL_VERSION_ALIAS ?= v2-serving-001
CLOUD_V2_SERVING_OUTPUT ?= ml/artifacts/serving-v2
CLOUD_V2_SERVING_URI ?= $(patsubst %/,%,$(CLOUD_V2_URI))/serving-001
PREDICTION_REQUEST ?= ml/prediction_request.json
PREDICTION_REGION ?= northern_europe
PREDICTION_CHANNEL ?= card

TRAIN_TARGETS := ml-cloud-submit-v1 ml-cloud-submit-v2
LOCAL_TRAIN_TARGETS := ml-local-train-v1 ml-local-train-v2
COMPARE_TARGETS := ml-evaluate-validation ml-evaluate-test

.PHONY: help ml-data-prepare ml-data-export ml-data-stage \
	ml-image-publish $(TRAIN_TARGETS) ml-cloud-download-models $(COMPARE_TARGETS) \
	ml-cloud-register-v1 ml-local-export-serving-v2 ml-cloud-stage-serving-v2 ml-cloud-register-serving-v2 \
	ml-cloud-deploy-v2 ml-cloud-predict-segment $(LOCAL_TRAIN_TARGETS)

help:
	@echo "ML workflow: prepare data, train, compare, register, deploy, verify."
	@echo "See docs/predictive-ml-workflow.md for the ordered commands."

# 1. Prepare data. Export can be repeated without rebuilding the BigQuery table.
ml-data-prepare:
	uv run --locked python -m data.prepare_ml_data --prepare

ml-data-export:
	uv run --locked python -m data.prepare_ml_data --export

# Stage only the train and validation files consumed by the cloud jobs.
ml-data-stage:
	gcloud storage cp --no-clobber "$(ML_DATA_DIR)/train.csv" "$(CLOUD_TRAINING_URI)/train.csv"
	gcloud storage cp --no-clobber "$(ML_DATA_DIR)/validation.csv" "$(CLOUD_TRAINING_URI)/validation.csv"

# 2. Train on Vertex AI. Publish the shared trainer when it needs building.
ml-image-publish:
	docker build --platform linux/amd64 \
		-t "$(TRAINER_IMAGE)" \
		-f ml/Dockerfile \
		ml
	gcloud auth configure-docker $(firstword $(subst /, ,$(TRAINER_IMAGE)))
	docker push "$(TRAINER_IMAGE)"

# Use fresh output prefixes in the job configs for reruns.
$(TRAIN_TARGETS): ml-cloud-submit-%:
	gcloud ai custom-jobs create \
		--project="$(GCP_PROJECT)" \
		--region="$(GCP_REGION)" \
		--display-name=ops-incident-risk-$* \
		--config=ml/custom-job-$*.yaml

# Wait for both jobs to succeed before downloading their artifacts.
ml-cloud-download-models:
	uv run --locked python -c "import sys; from pathlib import Path; Path(sys.argv[1]).mkdir(parents=True, exist_ok=True); Path(sys.argv[2]).mkdir(parents=True, exist_ok=True)" "$(CLOUD_V1_OUTPUT)" "$(CLOUD_V2_OUTPUT)"
	gcloud storage rsync --recursive "$(CLOUD_V1_URI)" "$(CLOUD_V1_OUTPUT)/"
	gcloud storage rsync --recursive "$(CLOUD_V2_URI)" "$(CLOUD_V2_OUTPUT)/"

# 3. Compare artifacts offline. Choose thresholds on validation and fix them for test.
ARTIFACT_SOURCE ?= cloud
model_a_cloud := $(CLOUD_V1_OUTPUT)
model_b_cloud := $(CLOUD_V2_OUTPUT)
model_a_local := $(LOCAL_V1_OUTPUT)
model_b_local := $(LOCAL_V2_OUTPUT)
report_cloud := ml/artifacts/evaluation-cloud
report_local := ml/artifacts/evaluation
EVAL_OUTPUT ?= $(report_$(ARTIFACT_SOURCE))

$(COMPARE_TARGETS): ml-evaluate-%:
	$(if $(and $(filter 1,$(words $(ARTIFACT_SOURCE))),$(filter cloud local,$(ARTIFACT_SOURCE))),,$(error Set ARTIFACT_SOURCE to cloud or local))
	$(if $(filter test,$*),$(if $(and $(strip $(V1_THRESHOLD)),$(strip $(V2_THRESHOLD))),,$(error Set V1_THRESHOLD and V2_THRESHOLD from the validation results)))
	uv run --locked python -m ml.evaluate \
		--model-a "$(model_a_$(ARTIFACT_SOURCE))" --model-b "$(model_b_$(ARTIFACT_SOURCE))" \
		--csv "$(ML_DATA_DIR)/$*.csv" --split "$*" --output "$(EVAL_OUTPUT)" $(if $(filter test,$*),--threshold-a "$(V1_THRESHOLD)" --threshold-b "$(V2_THRESHOLD)")

# 4. Create the parent registry entry once.
ml-cloud-register-v1:
	gcloud ai models upload \
		--project="$(GCP_PROJECT)" \
		--region="$(GCP_REGION)" \
		--display-name=ops-incident-risk \
		--artifact-uri="$(patsubst %/,%,$(CLOUD_V1_URI))/model/" \
		--container-image-uri="$(SERVING_IMAGE)" \
		--version-aliases=v1 \
		--version-description="Baseline XGBoost model with six features"

# Prepare and register the positional-input copy used for online prediction.
ml-local-export-serving-v2:
	uv run --locked python -m ml.export_serving_model \
		--source "$(CLOUD_V2_OUTPUT)" \
		--output "$(CLOUD_V2_SERVING_OUTPUT)" \
		--request "$(PREDICTION_REQUEST)"

ml-cloud-stage-serving-v2:
	gcloud storage cp --no-clobber "$(CLOUD_V2_SERVING_OUTPUT)/model/model.bst" "$(patsubst %/,%,$(CLOUD_V2_SERVING_URI))/model/model.bst"

ml-cloud-register-serving-v2:
	gcloud ai models upload \
		--project="$(GCP_PROJECT)" \
		--region="$(GCP_REGION)" \
		--display-name=ops-incident-risk \
		--parent-model="projects/$(GCP_PROJECT)/locations/$(GCP_REGION)/models/$(MODEL_ID)" \
		--artifact-uri="$(patsubst %/,%,$(CLOUD_V2_SERVING_URI))/model/" \
		--container-image-uri="$(SERVING_IMAGE)" \
		--version-aliases="$(SERVING_MODEL_VERSION_ALIAS)" \
		--version-description="V2 serving copy for positional feature inputs"

# 5. Assign v2 to the serving copy before deploying. This sends 100% of traffic to it.
ml-cloud-deploy-v2:
	gcloud ai endpoints deploy-model "$(VERTEX_ENDPOINT_ID)" \
		--project="$(GCP_PROJECT)" \
		--region="$(GCP_REGION)" \
		--model="$(MODEL_ID)@v2" \
		--display-name=incident-risk-v2 \
		--machine-type=n1-standard-2 \
		--min-replica-count=1 \
		--max-replica-count=1 \
		--traffic-split=0=100

# Verify the BigQuery-to-endpoint path using the model and endpoint configured in .env.
ml-cloud-predict-segment:
	uv run --locked python -m ml.predict --region "$(PREDICTION_REGION)" --channel "$(PREDICTION_CHANNEL)" $(if $(PREDICTION_DATASET),--dataset "$(PREDICTION_DATASET)") $(if $(PREDICTION_AS_OF),--as-of "$(PREDICTION_AS_OF)")

# Optional local training. Compare these artifacts with ARTIFACT_SOURCE=local.
local_v1 := $(LOCAL_V1_OUTPUT)
local_v2 := $(LOCAL_V2_OUTPUT)
$(LOCAL_TRAIN_TARGETS): ml-local-train-%:
	uv run --locked python -m ml.train \
		--model-version "$*" \
		--train-csv "$(ML_DATA_DIR)/train.csv" \
		--validation-csv "$(ML_DATA_DIR)/validation.csv" \
		--output "$(local_$*)"
