# Provider constraints and quota attribution for calls made by Terraform.

terraform {
  required_version = ">= 1.5.0"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 8.0"
    }
  }
}

provider "google" {
  project = var.project_id
  region  = var.region

  # Attribute quota and billing for provider requests to the configured project.
  billing_project       = var.project_id
  user_project_override = true
}
