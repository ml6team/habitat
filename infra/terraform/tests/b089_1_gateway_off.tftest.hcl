# B089.1: with the Cloud Run gateway off (the default), the environment plans without image
# variables and creates no Cloud Run service, no configuration secret and no registry, and
# enables none of the APIs only they use (design note 089).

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

run "gateway_off_needs_no_images" {
  command = apply
  module {
    source = "./envs/experiments"
  }

  assert {
    condition     = output.gateway_url == null && output.gateway_config_secret == null
    error_message = "With the Cloud Run gateway off there is no gateway service and no configuration secret."
  }

  assert {
    condition     = output.registry == null
    error_message = "With the Cloud Run gateway off there is no Artifact Registry repository."
  }

  assert {
    condition = length(setintersection(toset(output.services), toset([
      "run.googleapis.com", "secretmanager.googleapis.com", "artifactregistry.googleapis.com",
      "cloudtrace.googleapis.com", "modelarmor.googleapis.com",
    ]))) == 0
    error_message = "With the Cloud Run gateway off, the APIs only it uses stay disabled."
  }

  assert {
    condition     = length([for b in output.iam_bindings : b if startswith(b.resource, "secret:") || startswith(b.resource, "run:")]) == 0
    error_message = "With the Cloud Run gateway off, no secret or Cloud Run binding is granted."
  }
}
