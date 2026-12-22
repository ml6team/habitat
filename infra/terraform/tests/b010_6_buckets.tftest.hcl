# B010.6: every bucket is in an EU location with uniform bucket-level access, public access
# prevention enforced and versioning on (design note 010).

mock_provider "google" {}

run "workload_buckets" {
  command = apply
  module {
    source = "./modules/storage"
  }
  variables {
    project_id           = "habitat-test-project"
    location             = "europe-west4"
    constitution_writers = ["group:habitat-operators@example.com"]
  }

  assert {
    condition     = toset(keys(google_storage_bucket.this)) == toset(["runs", "artefacts", "constitution"])
    error_message = "Expected the runs, artefacts and constitution buckets."
  }

  assert {
    condition = alltrue([
      for b in google_storage_bucket.this : b.uniform_bucket_level_access && b.public_access_prevention == "enforced" && b.versioning[0].enabled
    ])
    error_message = "Every bucket needs uniform access, enforced public access prevention and versioning."
  }

  assert {
    condition = alltrue([
      for b in google_storage_bucket.this : contains(["eu", "europe-central2", "europe-north1", "europe-north2", "europe-southwest1", "europe-west1", "europe-west3", "europe-west4", "europe-west8", "europe-west9", "europe-west10", "europe-west12"], lower(b.location))
    ])
    error_message = "Every bucket must be in an EU location."
  }

  assert {
    condition     = alltrue([for b in google_storage_bucket.this : b.labels["managed-by"] == "terraform"])
    error_message = "Every bucket carries the standard labels."
  }
}

run "us_bucket_location_is_refused" {
  command = plan
  module {
    source = "./modules/storage"
  }
  variables {
    project_id           = "habitat-test-project"
    location             = "US"
    constitution_writers = ["group:habitat-operators@example.com"]
  }
  expect_failures = [var.location]
}

run "a_service_account_cannot_be_a_constitution_writer" {
  command = plan
  module {
    source = "./modules/storage"
  }
  variables {
    project_id           = "habitat-test-project"
    location             = "europe-west4"
    constitution_writers = ["serviceAccount:habitat-control@habitat-test-project.iam.gserviceaccount.com"]
  }
  expect_failures = [var.constitution_writers]
}

run "state_bucket" {
  command = apply
  module {
    source = "./bootstrap"
  }
  variables {
    project_id = "habitat-test-project"
  }

  assert {
    condition     = google_storage_bucket.state.uniform_bucket_level_access && google_storage_bucket.state.public_access_prevention == "enforced" && google_storage_bucket.state.versioning[0].enabled
    error_message = "The state bucket needs uniform access, enforced public access prevention and versioning."
  }

  assert {
    condition     = lower(google_storage_bucket.state.location) == "europe-west4"
    error_message = "The state bucket must be in the EU region."
  }
}
