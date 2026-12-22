# B089.5: M2b's apply enables what the local gateway's model calls, the budget and storage
# need, alerts at 50, 90 and 100%, and names the gateway's identity and the command that
# writes its credentials (design note 089).

mock_provider "google" {
  mock_data "google_project" {
    defaults = { number = "100000000001" }
  }
}
mock_provider "google-beta" {}

variables {
  project_id      = "habitat-test-project"
  billing_account = "000000-000000-000000"
  operator_group  = "group:habitat-operators@example.com"
  budget_amount   = 150
}

run "m2b_apply" {
  command = apply
  module {
    source = "./envs/experiments"
  }

  assert {
    condition = length(setsubtract(toset([
      "aiplatform.googleapis.com", "billingbudgets.googleapis.com", "cloudquotas.googleapis.com",
      "iamcredentials.googleapis.com", "pubsub.googleapis.com", "storage.googleapis.com",
    ]), toset(output.services))) == 0
    error_message = "M2b needs Vertex AI, budgets, quotas, IAM credentials, Pub/Sub and storage enabled."
  }

  assert {
    condition     = output.budget_alerts_topic != null
    error_message = "The budget publishes its alerts to a topic."
  }

  assert {
    condition     = output.gateway_service_account == "habitat-gateway@habitat-test-project.iam.gserviceaccount.com"
    error_message = "The outputs name the gateway's service account."
  }

  assert {
    condition     = strcontains(output.adc_command, "--impersonate-service-account=habitat-gateway@habitat-test-project.iam.gserviceaccount.com") && strcontains(output.adc_command, "CLOUDSDK_CONFIG=")
    error_message = "The outputs give the command that writes the gateway's credentials in their own gcloud directory."
  }
}

run "extra_services_are_added" {
  command = apply
  module {
    source = "./envs/experiments"
  }
  variables {
    extra_services = ["cloudcommerceconsumerprocurement.googleapis.com"]
  }

  assert {
    condition     = contains(output.services, "cloudcommerceconsumerprocurement.googleapis.com")
    error_message = "extra_services are enabled beside M2b's."
  }
}
