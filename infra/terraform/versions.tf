# Test harness root. `terraform test` runs from this directory; each run block in tests/
# loads the module under test (bootstrap, envs/experiments or a module) by its source.
terraform {
  required_version = ">= 1.9.0, < 2.0.0"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "8.5.0"
    }
    google-beta = {
      source  = "hashicorp/google-beta"
      version = "8.5.0"
    }
  }
}
