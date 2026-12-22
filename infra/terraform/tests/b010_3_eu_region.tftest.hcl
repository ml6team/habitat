# B010.3: a region outside the EU is refused when the variables are validated (design note 010).

mock_provider "google" {}
mock_provider "google-beta" {}

variables {
  project_id      = "habitat-test-project"
  billing_account = "000000-000000-000000"
  operator_group  = "group:habitat-operators@example.com"
  budget_amount   = 100
  gateway_image   = "europe-west4-docker.pkg.dev/habitat-test-project/habitat/agentgateway@sha256:0000000000000000000000000000000000000000000000000000000000000000"
  collector_image = "docker.io/otel/opentelemetry-collector-contrib@sha256:1111111111111111111111111111111111111111111111111111111111111111"
}

run "us_region_is_refused" {
  command = plan
  module {
    source = "./envs/experiments"
  }
  variables {
    region = "us-central1"
  }
  expect_failures = [var.region]
}

run "zurich_is_europe_but_not_eu" {
  command = plan
  module {
    source = "./envs/experiments"
  }
  variables {
    region = "europe-west6"
  }
  expect_failures = [var.region]
}

run "bootstrap_refuses_a_us_region" {
  command = plan
  module {
    source = "./bootstrap"
  }
  variables {
    region = "us-east1"
  }
  expect_failures = [var.region]
}

run "default_region_is_europe_west4" {
  command = plan
  module {
    source = "./envs/experiments"
  }
  assert {
    condition     = var.region == "europe-west4"
    error_message = "The default region must be europe-west4."
  }
}
