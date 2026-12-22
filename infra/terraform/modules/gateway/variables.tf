variable "project_id" {
  description = "Google Cloud project id."
  type        = string

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{4,28}[a-z0-9]$", var.project_id))
    error_message = "project_id must be a valid Google Cloud project id."
  }
}

variable "region" {
  description = "Cloud Run and Secret Manager region, in an EU member state."
  type        = string

  validation {
    condition     = contains(["europe-central2", "europe-north1", "europe-north2", "europe-southwest1", "europe-west1", "europe-west3", "europe-west4", "europe-west8", "europe-west9", "europe-west10", "europe-west12"], var.region)
    error_message = "region must be a Google Cloud region in an EU member state."
  }
}

variable "name_prefix" {
  description = "Prefix for the service and secret names."
  type        = string
  default     = "habitat"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,11}$", var.name_prefix))
    error_message = "name_prefix must be 2 to 12 lowercase letters, digits or hyphens, starting with a letter."
  }
}

variable "service_account_email" {
  description = "The gateway's own service account, the only identity with roles/aiplatform.user."
  type        = string

  validation {
    condition     = endswith(var.service_account_email, ".iam.gserviceaccount.com")
    error_message = "service_account_email must be a service account email."
  }
}

variable "image" {
  description = "agentgateway image pinned by digest, mirrored into this project's Artifact Registry or pulled from Docker Hub (Cloud Run pulls from those two)."
  type        = string

  validation {
    condition     = can(regex("@sha256:[0-9a-f]{64}$", var.image))
    error_message = "image must be pinned by digest (…@sha256:<64 hex characters>)."
  }
}

variable "collector_image" {
  description = "OpenTelemetry Collector (contrib) image pinned by digest. It runs as a sidecar and exports the gateway's OTLP traces to Cloud Trace."
  type        = string

  validation {
    condition     = can(regex("@sha256:[0-9a-f]{64}$", var.collector_image))
    error_message = "collector_image must be pinned by digest (…@sha256:<64 hex characters>)."
  }
}

variable "deploy" {
  description = "Create the Cloud Run service. False on the first apply: Habitat must first add the rendered configuration as a version of the config secret (infra/README.md)."
  type        = bool
  default     = false
}

variable "invokers" {
  description = "Callers allowed to invoke the gateway (roles/run.invoker), as name => IAM member. Never allUsers or allAuthenticatedUsers."
  type        = map(string)
  default     = {}

  validation {
    condition     = alltrue([for m in values(var.invokers) : !contains(["allUsers", "allAuthenticatedUsers"], m)])
    error_message = "The gateway must not be invokable by allUsers or allAuthenticatedUsers."
  }
}

variable "secret_env" {
  description = "Environment variables filled from existing Secret Manager secrets (name => secret id), for non-Google provider keys. Only the gateway receives them."
  type        = map(string)
  default     = {}

  validation {
    condition     = alltrue([for name in keys(var.secret_env) : can(regex("^[A-Z][A-Z0-9_]*$", name))])
    error_message = "secret_env keys must be environment variable names."
  }
}

variable "container_port" {
  description = "The listener Cloud Run routes to. Cloud Run exposes one port, so the rendered configuration serves models, MCP and A2A on it."
  type        = number
  default     = 4000
}

variable "max_instances" {
  description = "Upper bound on gateway instances."
  type        = number
  default     = 3

  validation {
    condition     = var.max_instances >= 1 && var.max_instances <= 20
    error_message = "max_instances must be between 1 and 20."
  }
}

variable "labels" {
  description = "Extra labels for the service and secrets."
  type        = map(string)
  default     = {}
}
