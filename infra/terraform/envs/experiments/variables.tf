variable "project_id" {
  description = "Google Cloud project id (created inside the organisation; see infra/README.md)."
  type        = string

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{4,28}[a-z0-9]$", var.project_id))
    error_message = "project_id must be a valid Google Cloud project id."
  }
}

variable "region" {
  description = "Region for every regional resource, in an EU member state."
  type        = string
  default     = "europe-west4"

  validation {
    condition     = contains(["europe-central2", "europe-north1", "europe-north2", "europe-southwest1", "europe-west1", "europe-west3", "europe-west4", "europe-west8", "europe-west9", "europe-west10", "europe-west12"], var.region)
    error_message = "region must be a Google Cloud region in an EU member state."
  }
}

variable "billing_account" {
  description = "Billing account id for the budget, XXXXXX-XXXXXX-XXXXXX. Keep it out of the repository."
  type        = string

  validation {
    condition     = can(regex("^[0-9A-F]{6}-[0-9A-F]{6}-[0-9A-F]{6}$", var.billing_account))
    error_message = "billing_account must look like 000000-000000-000000."
  }
}

variable "budget_amount" {
  description = "Monthly budget in the billing account's currency, whole units."
  type        = number

  validation {
    condition     = var.budget_amount > 0 && floor(var.budget_amount) == var.budget_amount
    error_message = "budget_amount must be a positive whole number."
  }
}

variable "operator_group" {
  description = "The human operator group, as an IAM member (group:name@domain). The only writer of the constitution bucket."
  type        = string

  validation {
    condition     = can(regex("^group:[^@\\s]+@[^@\\s]+$", var.operator_group))
    error_message = "operator_group must be an IAM group member: group:name@domain."
  }
}

variable "cloud_gateway" {
  description = "Build agentgateway's Cloud Run pieces: its configuration secret, the Artifact Registry repository and their APIs (note 010). Off for v1, whose gateway runs in the local compose stack with impersonated credentials (design note 089)."
  type        = bool
  default     = false

  validation {
    condition     = !var.cloud_gateway || (var.gateway_image != null && var.collector_image != null)
    error_message = "cloud_gateway needs gateway_image and collector_image, both pinned by digest."
  }
}

variable "gateway_image" {
  description = "agentgateway image pinned by digest (mirrored into this project's Artifact Registry). Only with cloud_gateway."
  type        = string
  default     = null

  validation {
    condition     = var.gateway_image == null || can(regex("@sha256:[0-9a-f]{64}$", var.gateway_image))
    error_message = "gateway_image must be pinned by digest."
  }
}

variable "collector_image" {
  description = "OpenTelemetry Collector (contrib) image pinned by digest, the gateway's tracing sidecar. Only with cloud_gateway."
  type        = string
  default     = null

  validation {
    condition     = var.collector_image == null || can(regex("@sha256:[0-9a-f]{64}$", var.collector_image))
    error_message = "collector_image must be pinned by digest."
  }
}

variable "extra_services" {
  description = "APIs to enable beside M2b's, for example cloudcommerceconsumerprocurement.googleapis.com when a partner model's Model Garden enablement asks for it."
  type        = list(string)
  default     = []

  validation {
    condition     = alltrue([for s in var.extra_services : endswith(s, ".googleapis.com")])
    error_message = "Each extra service must be a googleapis.com service name."
  }
}

variable "deploy_gateway" {
  description = "Create the gateway's Cloud Run service (with cloud_gateway). Set true after the rendered configuration is in its secret (infra/README.md)."
  type        = bool
  default     = false
}

variable "gateway_secret_env" {
  description = "Gateway environment variables filled from existing Secret Manager secrets (name => secret id), e.g. one non-Google key for a comparability run."
  type        = map(string)
  default     = {}
}

variable "force_destroy" {
  description = "Let destroy delete buckets that still hold objects. Set true only to tear the project down."
  type        = bool
  default     = false
}

variable "labels" {
  description = "Extra labels applied to every resource that supports labels."
  type        = map(string)
  default     = {}
}
