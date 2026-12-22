variable "project_id" {
  description = "Google Cloud project id the budget covers."
  type        = string

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{4,28}[a-z0-9]$", var.project_id))
    error_message = "project_id must be a valid Google Cloud project id."
  }
}

variable "region" {
  description = "Region where alert messages may be stored, in an EU member state."
  type        = string

  validation {
    condition     = contains(["europe-central2", "europe-north1", "europe-north2", "europe-southwest1", "europe-west1", "europe-west3", "europe-west4", "europe-west8", "europe-west9", "europe-west10", "europe-west12"], var.region)
    error_message = "region must be a Google Cloud region in an EU member state."
  }
}

variable "billing_account" {
  description = "Billing account id, XXXXXX-XXXXXX-XXXXXX. Supplied at apply time; never committed."
  type        = string

  validation {
    condition     = can(regex("^[0-9A-F]{6}-[0-9A-F]{6}-[0-9A-F]{6}$", var.billing_account))
    error_message = "billing_account must look like 000000-000000-000000."
  }
}

variable "amount" {
  description = "Monthly budget in the billing account's currency, in whole units."
  type        = number

  validation {
    condition     = var.amount > 0 && floor(var.amount) == var.amount
    error_message = "amount must be a positive whole number."
  }
}

variable "alert_thresholds" {
  description = "Fractions of the budget at which alerts fire, on current spend. Habitat pauses improvers on the 1.0 alert."
  type        = list(number)
  default     = [0.5, 0.9, 1.0]

  validation {
    condition     = contains(var.alert_thresholds, 1.0) && alltrue([for t in var.alert_thresholds : t > 0 && t <= 2])
    error_message = "alert_thresholds must include 1.0 and lie in (0, 2]."
  }
}

variable "name_prefix" {
  description = "Prefix for the budget and topic names."
  type        = string
  default     = "habitat"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,11}$", var.name_prefix))
    error_message = "name_prefix must be 2 to 12 lowercase letters, digits or hyphens, starting with a letter."
  }
}

variable "labels" {
  description = "Extra labels for the alerts topic. Budgets themselves take no labels."
  type        = map(string)
  default     = {}
}
