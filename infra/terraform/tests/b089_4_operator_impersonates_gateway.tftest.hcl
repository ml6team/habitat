# B089.4: the operator group may impersonate the gateway's service account and no other, and
# only that service account holds roles/aiplatform.user (design note 089; B010.4).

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
}

run "the_operator_group_impersonates_the_gateway" {
  command = apply
  module {
    source = "./envs/experiments"
  }

  assert {
    condition = [
      for b in output.iam_bindings : b.resource
      if b.role == "roles/iam.serviceAccountTokenCreator"
      ] == [
      "serviceAccount:${output.service_accounts["gateway"].email}",
    ]
    error_message = "Token creation must be granted on the gateway's service account, once, and on no other."
  }

  assert {
    condition = alltrue([
      for b in output.iam_bindings : b.member == var.operator_group
      if b.role == "roles/iam.serviceAccountTokenCreator"
    ])
    error_message = "Only the operator group may impersonate the gateway."
  }

  assert {
    condition = [
      for b in output.iam_bindings : b.member if b.role == "roles/aiplatform.user"
    ] == [output.service_accounts["gateway"].member]
    error_message = "Only the gateway's service account holds roles/aiplatform.user."
  }
}
