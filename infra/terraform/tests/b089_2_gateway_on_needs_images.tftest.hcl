# B089.2: with the Cloud Run gateway on, both images must be pinned (design note 089).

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

run "gateway_on_without_images_is_refused" {
  command = plan
  module {
    source = "./envs/experiments"
  }
  variables {
    cloud_gateway = true
  }
  expect_failures = [var.cloud_gateway]
}

run "an_image_not_pinned_by_digest_is_refused" {
  command = plan
  module {
    source = "./envs/experiments"
  }
  variables {
    cloud_gateway   = true
    gateway_image   = "cr.agentgateway.dev/agentgateway:v1.5.0"
    collector_image = "docker.io/otel/opentelemetry-collector-contrib@sha256:1111111111111111111111111111111111111111111111111111111111111111"
  }
  expect_failures = [var.gateway_image]
}

run "gateway_on_with_images_builds_it" {
  command = apply
  module {
    source = "./envs/experiments"
  }
  variables {
    cloud_gateway   = true
    gateway_image   = "europe-west4-docker.pkg.dev/habitat-test-project/habitat/agentgateway@sha256:0000000000000000000000000000000000000000000000000000000000000000"
    collector_image = "docker.io/otel/opentelemetry-collector-contrib@sha256:1111111111111111111111111111111111111111111111111111111111111111"
  }

  assert {
    condition     = output.gateway_config_secret != null && output.registry != null
    error_message = "With the Cloud Run gateway on, its configuration secret and the registry exist."
  }

  assert {
    condition     = contains(output.services, "run.googleapis.com") && contains(output.services, "secretmanager.googleapis.com")
    error_message = "With the Cloud Run gateway on, Cloud Run and Secret Manager are enabled."
  }
}
