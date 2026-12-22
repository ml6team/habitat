variable "project_id" {
  description = "Google Cloud project id, created beforehand inside the organisation (infra/README.md)."
  type        = string

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{4,28}[a-z0-9]$", var.project_id))
    error_message = "project_id must be a valid Google Cloud project id."
  }
}

variable "region" {
  description = "Region for the state bucket, in an EU member state."
  type        = string
  default     = "europe-west4"

  validation {
    condition     = contains(["europe-central2", "europe-north1", "europe-north2", "europe-southwest1", "europe-west1", "europe-west3", "europe-west4", "europe-west8", "europe-west9", "europe-west10", "europe-west12"], var.region)
    error_message = "region must be a Google Cloud region in an EU member state."
  }
}

variable "labels" {
  description = "Extra labels for the state bucket."
  type        = map(string)
  default     = {}
}
