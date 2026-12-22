# Separate the runtime and training identities, then grant each access to its backends.

# --------------------------------------------------
# Service accounts
# --------------------------------------------------

resource "google_service_account" "runtime" {
  project      = var.project_id
  account_id   = "ops-agent-runtime"
  display_name = "Ops Intelligence Agent Runtime"

  depends_on = [
    google_project_service.apis
  ]
}

resource "google_service_account" "training" {
  project      = var.project_id
  account_id   = "ops-ml-training"
  display_name = "Ops Intelligence ML Training"

  depends_on = [
    google_project_service.apis
  ]
}

# --------------------------------------------------
# Runtime project permissions
# --------------------------------------------------

locals {
  runtime_roles = toset([
    "roles/aiplatform.user",
    "roles/aiplatform.sessionUser",
    "roles/bigquery.jobUser",
    "roles/datastore.user",
    "roles/logging.logWriter",
    "roles/monitoring.metricWriter",
    "roles/cloudtrace.agent",
    "roles/telemetry.writer"
  ])

  training_roles = toset([
    "roles/aiplatform.user",
    "roles/bigquery.jobUser",
    "roles/logging.logWriter"
  ])
}

resource "google_project_iam_member" "runtime" {
  for_each = local.runtime_roles

  project = var.project_id
  role    = each.value
  member  = "serviceAccount:${google_service_account.runtime.email}"
}

resource "google_project_iam_member" "training" {
  for_each = local.training_roles

  project = var.project_id
  role    = each.value
  member  = "serviceAccount:${google_service_account.training.email}"
}

# Grant cross-project access only when the operator supplies their app project number.
moved {
  from = google_project_iam_member.gemini_enterprise_service_agent
  to   = google_project_iam_member.gemini_enterprise_service_agent[0]
}

resource "google_project_iam_member" "gemini_enterprise_service_agent" {
  count = var.gemini_enterprise_project_number == null ? 0 : 1

  project = var.project_id
  role    = "roles/discoveryengine.serviceAgent"
  member  = "serviceAccount:service-${var.gemini_enterprise_project_number}@gcp-sa-discoveryengine.iam.gserviceaccount.com"
}

resource "google_service_account_iam_member" "deployer_act_as" {
  count = var.agent_deployer_member == null ? 0 : 1

  service_account_id = google_service_account.runtime.name
  role               = "roles/iam.serviceAccountUser"
  member             = var.agent_deployer_member
}

# --------------------------------------------------
# BigQuery dataset permissions
# --------------------------------------------------

resource "google_bigquery_dataset_iam_member" "runtime_reader" {
  for_each = google_bigquery_dataset.ops

  project    = var.project_id
  dataset_id = each.value.dataset_id
  role       = "roles/bigquery.dataViewer"
  member     = "serviceAccount:${google_service_account.runtime.email}"
}

resource "google_bigquery_dataset_iam_member" "training_reader" {
  for_each = google_bigquery_dataset.ops

  project    = var.project_id
  dataset_id = each.value.dataset_id
  role       = "roles/bigquery.dataViewer"
  member     = "serviceAccount:${google_service_account.training.email}"
}

# --------------------------------------------------
# Cloud Storage permissions
# --------------------------------------------------

resource "google_storage_bucket_iam_member" "runtime_reader" {
  bucket = google_storage_bucket.artifacts.name
  role   = "roles/storage.objectViewer"
  member = "serviceAccount:${google_service_account.runtime.email}"
}

resource "google_storage_bucket_iam_member" "runtime_bucket_viewer" {
  bucket = google_storage_bucket.artifacts.name
  role   = "roles/storage.bucketViewer"
  member = "serviceAccount:${google_service_account.runtime.email}"
}

resource "google_storage_bucket_iam_member" "training_objects" {
  bucket = google_storage_bucket.artifacts.name
  role   = "roles/storage.objectUser"
  member = "serviceAccount:${google_service_account.training.email}"
}

resource "google_storage_bucket_iam_member" "deployer_staging_bucket" {
  count = var.agent_deployer_member == null ? 0 : 1

  bucket = google_storage_bucket.artifacts.name
  role   = "roles/storage.bucketViewer"
  member = var.agent_deployer_member
}

# Restrict the deployer's uploads to the runtime package prefix.
resource "google_storage_bucket_iam_member" "deployer_staging_upload" {
  count = var.agent_deployer_member == null ? 0 : 1

  bucket = google_storage_bucket.artifacts.name
  role   = "roles/storage.objectCreator"
  member = var.agent_deployer_member

  condition {
    title      = "AgentRuntimeStaging"
    expression = "resource.name.startsWith('projects/_/buckets/${google_storage_bucket.artifacts.name}/objects/agent-runtime/ops-intelligence-agent-v2/')"
  }
}
