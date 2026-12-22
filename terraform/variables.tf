# Sandbox settings. Supply environment-specific values in the ignored terraform.tfvars file.

variable "project_id" {
  description = "Google Cloud project ID."
  type        = string
}

variable "region" {
  description = "Primary Google Cloud region."
  type        = string
  default     = "europe-west1"
}

variable "agent_deployer_member" {
  description = "Optional IAM member for Agent Runtime deployment, such as user:operator@example.com or serviceAccount:ci@example.iam.gserviceaccount.com."
  type        = string
  default     = null
}

variable "billing_account_id" {
  description = "Existing Google Cloud billing account ID."
  type        = string
}

variable "budget_amount" {
  description = "Monthly project budget in billing account currency."
  type        = number
  default     = 50

  validation {
    condition     = var.budget_amount > 0
    error_message = "Budget amount must be greater than zero."
  }
}

variable "budget_currency" {
  description = "Currency of the billing account."
  type        = string
  default     = "SEK"
}

variable "budget_email" {
  description = "Email address for budget notifications."
  type        = string
}

variable "gemini_enterprise_project_number" {
  description = "Optional numeric project number of your Gemini Enterprise app for cross-project access."
  type        = string
  default     = null

  validation {
    condition     = var.gemini_enterprise_project_number == null ? true : can(regex("^[0-9]+$", var.gemini_enterprise_project_number))
    error_message = "Use the numeric Google Cloud project number."
  }
}
