# B010.7: the budget alerts at 50, 90 and 100% to a Pub/Sub topic (design note 010).

mock_provider "google" {
  mock_data "google_project" {
    defaults = { number = "100000000001" }
  }
}

run "alerts_at_half_ninety_and_full" {
  command = apply
  module {
    source = "./modules/budget"
  }
  variables {
    project_id      = "habitat-test-project"
    region          = "europe-west4"
    billing_account = "000000-000000-000000"
    amount          = 100
  }

  assert {
    condition     = [for r in google_billing_budget.this.threshold_rules : r.threshold_percent] == [0.5, 0.9, 1.0]
    error_message = "The budget must alert at 50, 90 and 100%."
  }

  assert {
    condition     = google_billing_budget.this.all_updates_rule[0].pubsub_topic == google_pubsub_topic.alerts.id
    error_message = "Budget alerts must publish to the alerts topic."
  }

  assert {
    condition     = toset(google_billing_budget.this.budget_filter[0].projects) == toset(["projects/100000000001"])
    error_message = "The budget must be scoped to this project."
  }

  assert {
    condition     = google_pubsub_topic_iam_member.budget_publisher.member == "serviceAccount:billing-budget-alert@system.gserviceaccount.com"
    error_message = "The billing budget service must be allowed to publish to the topic."
  }
}

run "billing_account_format_is_checked" {
  command = plan
  module {
    source = "./modules/budget"
  }
  variables {
    project_id      = "habitat-test-project"
    region          = "europe-west4"
    billing_account = "not-a-billing-account"
    amount          = 100
  }
  expect_failures = [var.billing_account]
}
