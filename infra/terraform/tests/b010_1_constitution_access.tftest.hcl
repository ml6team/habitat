# B010.1: no workload service account can write the constitution bucket; only the
# operator group can. Only the grader's service account can read it (design note 010).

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

run "constitution_is_written_only_by_the_operator_group" {
  command = apply
  module {
    source = "./envs/experiments"
  }

  assert {
    condition = alltrue([
      for b in output.iam_bindings : b.member == var.operator_group
      if b.resource == "bucket:${output.buckets.constitution}" && contains(
        ["roles/storage.admin", "roles/storage.objectAdmin", "roles/storage.objectCreator", "roles/storage.objectUser", "roles/storage.legacyBucketWriter", "roles/storage.legacyBucketOwner"],
        b.role,
      )
    ])
    error_message = "Only the operator group may hold a write role on the constitution bucket."
  }

  assert {
    condition = anytrue([
      for b in output.iam_bindings : b.member == var.operator_group && b.role == "roles/storage.objectAdmin"
      if b.resource == "bucket:${output.buckets.constitution}"
    ])
    error_message = "The operator group must be able to write the constitution bucket."
  }

  assert {
    condition = length([
      for b in output.iam_bindings : b
      if b.resource == "project" && contains(
        ["roles/storage.admin", "roles/storage.objectAdmin", "roles/storage.objectCreator", "roles/storage.objectUser", "roles/owner", "roles/editor"],
        b.role,
      )
    ]) == 0
    error_message = "No workload service account may hold a project-wide storage write role, which would reach the constitution bucket."
  }

  assert {
    condition = alltrue([
      for b in output.iam_bindings : b.member == output.service_accounts["grader"].member
      if b.resource == "bucket:${output.buckets.constitution}" && b.member != var.operator_group
    ])
    error_message = "Only the grader's service account may hold any role on the constitution bucket."
  }

  assert {
    condition = anytrue([
      for b in output.iam_bindings : b.member == output.service_accounts["grader"].member && b.role == "roles/storage.objectViewer"
      if b.resource == "bucket:${output.buckets.constitution}"
    ])
    error_message = "The grader's service account must be able to read the constitution bucket."
  }
}
