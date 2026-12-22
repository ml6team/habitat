# A monthly budget on this project with alerts published to Pub/Sub. `habitat run`
# subscribes and pauses all improvers when the 100% alert fires.
data "google_project" "this" {
  project_id = var.project_id
}

resource "google_pubsub_topic" "alerts" {
  project = var.project_id
  name    = "${var.name_prefix}-budget-alerts"
  labels  = merge(var.labels, { app = "habitat", managed-by = "terraform", component = "budget" })

  message_storage_policy {
    allowed_persistence_regions = [var.region]
  }
}

# Cloud Billing publishes budget notifications as this Google-managed identity.
resource "google_pubsub_topic_iam_member" "budget_publisher" {
  project = var.project_id
  topic   = google_pubsub_topic.alerts.name
  role    = "roles/pubsub.publisher"
  member  = "serviceAccount:billing-budget-alert@system.gserviceaccount.com"
}

resource "google_billing_budget" "this" {
  billing_account = var.billing_account
  display_name    = "${var.name_prefix} ${var.project_id}"

  budget_filter {
    projects = ["projects/${data.google_project.this.number}"]
  }

  amount {
    specified_amount {
      units = tostring(var.amount)
    }
  }

  dynamic "threshold_rules" {
    for_each = var.alert_thresholds
    content {
      threshold_percent = threshold_rules.value
      spend_basis       = "CURRENT_SPEND"
    }
  }

  all_updates_rule {
    pubsub_topic   = google_pubsub_topic.alerts.id
    schema_version = "1.0"
  }
}
