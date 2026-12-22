variable "project_id" {
  description = "Google Cloud project id."
  type        = string

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{4,28}[a-z0-9]$", var.project_id))
    error_message = "project_id must be a valid Google Cloud project id."
  }
}

variable "name_prefix" {
  description = "Prefix for service account ids, e.g. habitat-gateway."
  type        = string
  default     = "habitat"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,11}$", var.name_prefix))
    error_message = "name_prefix must be 2 to 12 lowercase letters, digits or hyphens, starting with a letter."
  }
}

variable "project_roles" {
  description = "Project-level roles per component. Only the gateway calls models (roles/aiplatform.user); no component gets project-wide storage roles, so bucket access is granted per bucket in the storage module."
  type        = map(list(string))
  default = {
    gateway  = ["roles/aiplatform.user", "roles/cloudtrace.agent", "roles/logging.logWriter", "roles/monitoring.metricWriter"]
    control  = ["roles/cloudtrace.agent", "roles/logging.logWriter", "roles/monitoring.metricWriter"]
    rollout  = ["roles/cloudtrace.agent", "roles/logging.logWriter"]
    grader   = ["roles/cloudtrace.agent", "roles/logging.logWriter"]
    trainer  = ["roles/logging.logWriter"]
    frontend = ["roles/logging.logWriter"]
  }

  validation {
    condition     = toset(keys(var.project_roles)) == toset(["gateway", "control", "rollout", "grader", "trainer", "frontend"])
    error_message = "project_roles must name exactly the components gateway, control, rollout, grader, trainer and frontend."
  }

  validation {
    condition = alltrue(flatten([
      for component, roles in var.project_roles : [
        for role in roles : !contains(["roles/owner", "roles/editor", "roles/storage.admin", "roles/storage.objectAdmin", "roles/storage.objectCreator", "roles/storage.objectUser", "roles/iam.serviceAccountKeyAdmin"], role)
      ]
    ]))
    error_message = "No component may hold a basic role, a project-wide storage write role or the service-account key admin role."
  }

  validation {
    condition = alltrue([
      for component, roles in var.project_roles : component == "gateway" || !contains(roles, "roles/aiplatform.user")
    ])
    error_message = "Only the gateway may hold roles/aiplatform.user."
  }
}

variable "impersonators" {
  description = "People who may mint a component's access tokens, as component => members: roles/iam.serviceAccountTokenCreator on that service account alone, never on the project. M2b grants the operator group on the gateway, whose identity the local agentgateway's credentials impersonate (design note 089)."
  type        = map(list(string))
  default     = {}

  validation {
    condition     = alltrue([for component in keys(var.impersonators) : component == "gateway"])
    error_message = "Only the gateway's service account may be impersonated."
  }

  validation {
    condition = alltrue(flatten([
      for component, members in var.impersonators : [
        for m in members : startswith(m, "group:") || startswith(m, "user:")
      ]
    ]))
    error_message = "Impersonators must be people (group: or user: members), never a service account."
  }
}
