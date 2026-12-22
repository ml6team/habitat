# B010.4: only the gateway's service account holds roles/aiplatform.user (design note 010).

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
  budget_amount   = 100
  gateway_image   = "europe-west4-docker.pkg.dev/habitat-test-project/habitat/agentgateway@sha256:0000000000000000000000000000000000000000000000000000000000000000"
  collector_image = "docker.io/otel/opentelemetry-collector-contrib@sha256:1111111111111111111111111111111111111111111111111111111111111111"
}

run "only_the_gateway_calls_models" {
  command = apply
  module {
    source = "./envs/experiments"
  }

  assert {
    condition = alltrue([
      for b in output.iam_bindings : b.member == output.service_accounts["gateway"].member
      if b.role == "roles/aiplatform.user"
    ])
    error_message = "A service account other than the gateway's holds roles/aiplatform.user."
  }

  assert {
    condition = length([
      for b in output.iam_bindings : b
      if b.role == "roles/aiplatform.user" && b.member == output.service_accounts["gateway"].member
    ]) == 1
    error_message = "The gateway's service account must hold roles/aiplatform.user exactly once."
  }
}
