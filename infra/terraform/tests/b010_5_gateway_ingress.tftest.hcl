# B010.5: the gateway's Cloud Run service has internal ingress and no public invoker
# (design note 010).

mock_provider "google" {}

variables {
  project_id            = "habitat-test-project"
  region                = "europe-west4"
  service_account_email = "habitat-gateway@habitat-test-project.iam.gserviceaccount.com"
  image                 = "europe-west4-docker.pkg.dev/habitat-test-project/habitat/agentgateway@sha256:0000000000000000000000000000000000000000000000000000000000000000"
  collector_image       = "docker.io/otel/opentelemetry-collector-contrib@sha256:1111111111111111111111111111111111111111111111111111111111111111"
  invokers              = { control = "serviceAccount:habitat-control@habitat-test-project.iam.gserviceaccount.com" }
  deploy                = true
}

run "ingress_is_internal_and_invokers_are_named" {
  command = apply
  module {
    source = "./modules/gateway"
  }

  assert {
    condition     = google_cloud_run_v2_service.gateway[0].ingress == "INGRESS_TRAFFIC_INTERNAL_ONLY"
    error_message = "The gateway must accept internal traffic only."
  }

  assert {
    condition     = google_cloud_run_v2_service.gateway[0].invoker_iam_disabled == false
    error_message = "The invoker IAM check must stay on."
  }

  assert {
    condition = alltrue([
      for m in google_cloud_run_v2_service_iam_member.invoker : !contains(["allUsers", "allAuthenticatedUsers"], m.member)
    ])
    error_message = "The gateway must have no public invoker."
  }

  assert {
    condition     = google_cloud_run_v2_service.gateway[0].template[0].service_account == var.service_account_email
    error_message = "The gateway must run as its own service account."
  }
}

run "all_users_cannot_invoke" {
  command = plan
  module {
    source = "./modules/gateway"
  }
  variables {
    invokers = { public = "allUsers" }
  }
  expect_failures = [var.invokers]
}

run "all_authenticated_users_cannot_invoke" {
  command = plan
  module {
    source = "./modules/gateway"
  }
  variables {
    invokers = { public = "allAuthenticatedUsers" }
  }
  expect_failures = [var.invokers]
}

run "image_needs_a_digest" {
  command = plan
  module {
    source = "./modules/gateway"
  }
  variables {
    image = "cr.agentgateway.dev/agentgateway:v1.5.0"
  }
  expect_failures = [var.image]
}
