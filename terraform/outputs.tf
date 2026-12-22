# Resource names and IDs used by the local setup, training, and deployment workflows.

output "project_id" {
  description = "Google Cloud project ID."
  value       = var.project_id
}

output "project_number" {
  description = "Google Cloud project number."
  value       = data.google_project.current.number
}

output "region" {
  value = var.region
}

output "bigquery_live_dataset" {
  value = google_bigquery_dataset.ops["ops_live"].dataset_id
}

output "bigquery_eval_dataset" {
  value = google_bigquery_dataset.ops["ops_eval_v1"].dataset_id
}

output "artifacts_bucket" {
  value = google_storage_bucket.artifacts.name
}

output "firestore_database" {
  value = google_firestore_database.incidents.name
}

output "artifact_registry_repository" {
  value = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.ml.repository_id}"
}

output "runtime_service_account" {
  value = google_service_account.runtime.email
}

output "training_service_account" {
  value = google_service_account.training.email
}

output "budget_id" {
  value = google_billing_budget.monthly.id
}

output "vertex_endpoint_id" {
  description = "Vertex AI prediction endpoint identifier"
  value       = google_vertex_ai_endpoint.incident_risk.name
}