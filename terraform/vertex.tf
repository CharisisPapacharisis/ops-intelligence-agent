# Create an empty prediction endpoint. Model registration and deployment are separate ML steps.

resource "google_vertex_ai_endpoint" "incident_risk" {
  project  = var.project_id
  location = var.region

  # Vertex AI requires a numeric endpoint ID distinct from the display name.
  name         = "100001"
  display_name = "ops-incident-risk-endpoint"

  labels = merge(local.labels, { purpose = "incident-prediction" })

  depends_on = [google_project_service.apis["aiplatform.googleapis.com"]]
}
