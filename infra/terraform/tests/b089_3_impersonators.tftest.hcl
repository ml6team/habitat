# B089.3: only people may impersonate a component, only the gateway may be impersonated, and
# token creation is never granted on the project (design note 089).

mock_provider "google" {}

run "a_service_account_cannot_impersonate" {
  command = plan
  module {
    source = "./modules/iam"
  }
  variables {
    project_id    = "habitat-test-project"
    impersonators = { gateway = ["serviceAccount:other@habitat-test-project.iam.gserviceaccount.com"] }
  }
  expect_failures = [var.impersonators]
}

run "only_the_gateway_may_be_impersonated" {
  command = plan
  module {
    source = "./modules/iam"
  }
  variables {
    project_id    = "habitat-test-project"
    impersonators = { grader = ["group:habitat-operators@example.com"] }
  }
  expect_failures = [var.impersonators]
}

run "token_creation_is_granted_on_the_service_account_only" {
  command = apply
  module {
    source = "./modules/iam"
  }
  variables {
    project_id    = "habitat-test-project"
    impersonators = { gateway = ["group:habitat-operators@example.com"] }
  }

  assert {
    condition     = alltrue([for b in output.iam_bindings : b.resource != "project" if b.role == "roles/iam.serviceAccountTokenCreator"])
    error_message = "roles/iam.serviceAccountTokenCreator must never be granted on the project."
  }

  assert {
    condition     = length([for b in output.iam_bindings : b if b.role == "roles/iam.serviceAccountTokenCreator"]) == 1
    error_message = "One token-creator grant: the operator group on the gateway's service account."
  }
}
