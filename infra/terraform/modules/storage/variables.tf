variable "project_id" {
  description = "Google Cloud project id; also the bucket name prefix, so names stay globally unique."
  type        = string

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{4,28}[a-z0-9]$", var.project_id))
    error_message = "project_id must be a valid Google Cloud project id."
  }
}

variable "location" {
  description = "Bucket location: an EU region, or the EU multi-region."
  type        = string

  validation {
    condition     = contains(["eu", "europe-central2", "europe-north1", "europe-north2", "europe-southwest1", "europe-west1", "europe-west3", "europe-west4", "europe-west8", "europe-west9", "europe-west10", "europe-west12"], lower(var.location))
    error_message = "location must be EU or a region in an EU member state."
  }
}

variable "name_prefix" {
  description = "Middle part of bucket names: <project_id>-<name_prefix>-<bucket>."
  type        = string
  default     = "habitat"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,11}$", var.name_prefix))
    error_message = "name_prefix must be 2 to 12 lowercase letters, digits or hyphens, starting with a letter."
  }
}

variable "writers" {
  description = "Members with roles/storage.objectAdmin on the runs and artefacts buckets, as name => IAM member. Names key the grants, so they must be known at plan time. The control plane is the single writer (ADR event-log)."
  type = object({
    runs      = map(string)
    artefacts = map(string)
  })
  default = { runs = {}, artefacts = {} }
}

variable "readers" {
  description = "Members with roles/storage.objectViewer on the runs and artefacts buckets, as name => IAM member."
  type = object({
    runs      = map(string)
    artefacts = map(string)
  })
  default = { runs = {}, artefacts = {} }
}

variable "constitution_writers" {
  description = "Human IAM members (group: or user:) who may write the constitution bucket. Design principle 2: no workload identity writes it."
  type        = list(string)

  validation {
    condition     = length(var.constitution_writers) > 0 && alltrue([for m in var.constitution_writers : startswith(m, "group:") || startswith(m, "user:")])
    error_message = "constitution_writers must be one or more human members (group: or user:), never a service account."
  }
}

variable "constitution_readers" {
  description = "Workload identities that may read the constitution bucket, as name => IAM member: the grader only."
  type        = map(string)
  default     = {}

  validation {
    condition     = length(var.constitution_readers) <= 1
    error_message = "Only one workload identity, the grader's, may read the constitution bucket."
  }
}

variable "force_destroy" {
  description = "Delete objects when a bucket is destroyed. Leave false except to tear the project down."
  type        = bool
  default     = false
}

variable "labels" {
  description = "Extra labels for every bucket."
  type        = map(string)
  default     = {}
}
