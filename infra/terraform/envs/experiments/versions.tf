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

  # The bucket comes from bootstrap: terraform init -backend-config="bucket=<state_bucket>".
  backend "gcs" {
    prefix = "habitat/experiments"
  }
}

# Billing budgets are called with the caller's application default credentials, which
# need a quota project: user_project_override sends this project as that project.
provider "google" {
  project               = var.project_id
  region                = var.region
  billing_project       = var.project_id
  user_project_override = true
  default_labels        = merge(var.labels, { app = "habitat", managed-by = "terraform", environment = "experiments" })
}

provider "google-beta" {
  project               = var.project_id
  region                = var.region
  billing_project       = var.project_id
  user_project_override = true
  default_labels        = merge(var.labels, { app = "habitat", managed-by = "terraform", environment = "experiments" })
}
