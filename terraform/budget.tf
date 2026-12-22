# Send project-scoped spend alerts. The budget does not cap consumption.

resource "google_monitoring_notification_channel" "budget_email" {
  project      = var.project_id
  display_name = "Ops Intelligence Budget Email"
  type         = "email"

  labels = {
    email_address = var.budget_email
  }

  depends_on = [
    google_project_service.apis
  ]
}

resource "google_billing_budget" "monthly" {
  billing_account = var.billing_account_id
  display_name    = "Ops Intelligence Agent - Monthly Budget"

  budget_filter {
    projects = [
      "projects/${data.google_project.current.number}"
    ]

    credit_types_treatment = "EXCLUDE_ALL_CREDITS"
    calendar_period        = "MONTH"
  }

  amount {
    specified_amount {
      currency_code = var.budget_currency
      units         = tostring(floor(var.budget_amount))
      nanos         = floor((var.budget_amount - floor(var.budget_amount)) * 1000000000)
    }
  }

  threshold_rules {
    threshold_percent = 0.5
    spend_basis       = "CURRENT_SPEND"
  }

  threshold_rules {
    threshold_percent = 0.8
    spend_basis       = "CURRENT_SPEND"
  }

  threshold_rules {
    threshold_percent = 1.0
    spend_basis       = "CURRENT_SPEND"
  }

  all_updates_rule {
    monitoring_notification_channels = [
      google_monitoring_notification_channel.budget_email.name
    ]

    disable_default_iam_recipients = false
  }

  depends_on = [
    google_project_service.apis
  ]
}
