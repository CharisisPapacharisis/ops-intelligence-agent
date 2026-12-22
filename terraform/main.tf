# Shared sandbox resources for operational analytics, evaluation, and incident storage.

data "google_project" "current" {
  project_id = var.project_id
}

locals {
  labels = {
    project     = "ops-intelligence-agent"
    environment = "dev"
    managed_by  = "terraform"
  }

  required_apis = toset([
    "serviceusage.googleapis.com",
    "cloudresourcemanager.googleapis.com",
    "iam.googleapis.com",
    "iamcredentials.googleapis.com",
    "aiplatform.googleapis.com",
    "bigquery.googleapis.com",
    "storage.googleapis.com",
    "firestore.googleapis.com",
    "artifactregistry.googleapis.com",
    "logging.googleapis.com",
    "monitoring.googleapis.com",
    "cloudtrace.googleapis.com",
    "telemetry.googleapis.com",
    "billingbudgets.googleapis.com",
    "cloudbilling.googleapis.com"
  ])

  # The snapshot is created separately after loading the initial operational data.
  datasets = {
    ops_live    = "Mutable operational data"
    ops_eval_v1 = "Frozen regression evaluation data"
  }
}

# --------------------------------------------------
# Google Cloud APIs
# --------------------------------------------------

resource "google_project_service" "apis" {
  for_each = local.required_apis

  project = var.project_id
  service = each.value

  disable_on_destroy = false
}

# --------------------------------------------------
# BigQuery datasets
# --------------------------------------------------

resource "google_bigquery_dataset" "ops" {
  for_each = local.datasets

  project     = var.project_id
  dataset_id  = each.key
  description = each.value
  location    = var.region

  labels = local.labels

  delete_contents_on_destroy = false

  depends_on = [
    google_project_service.apis
  ]
}

# --------------------------------------------------
# Cloud Storage
# --------------------------------------------------

resource "google_storage_bucket" "artifacts" {
  project  = var.project_id
  name     = "${var.project_id}-ops-artifacts"
  location = var.region

  storage_class = "STANDARD"

  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"

  force_destroy = false

  labels = local.labels

  versioning {
    enabled = true
  }

  # Expire older archived generations while keeping recent versions for provenance.
  lifecycle_rule {
    condition {
      num_newer_versions = 3
      with_state         = "ARCHIVED"
    }

    action {
      type = "Delete"
    }
  }

  depends_on = [
    google_project_service.apis
  ]
}

# --------------------------------------------------
# Firestore
# --------------------------------------------------

resource "google_firestore_database" "incidents" {
  project     = var.project_id
  name        = "ops-incidents"
  location_id = var.region
  type        = "FIRESTORE_NATIVE"

  concurrency_mode = "PESSIMISTIC"

  delete_protection_state = "DELETE_PROTECTION_DISABLED"
  # Terraform leaves the incident database in place when its resource is removed.
  deletion_policy = "ABANDON"

  depends_on = [
    google_project_service.apis
  ]
}

# --------------------------------------------------
# Artifact Registry
# --------------------------------------------------

resource "google_artifact_registry_repository" "ml" {
  project       = var.project_id
  location      = var.region
  repository_id = "ops-ml"
  description   = "Predictive ML training artifacts"
  format        = "DOCKER"

  labels = local.labels

  depends_on = [
    google_project_service.apis
  ]
}
