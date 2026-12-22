# One service account per component, least-privilege project roles, and no key files.
# People use application default credentials and service-account impersonation.
locals {
  # Emails follow Google's fixed format, so members are known at plan time and every
  # binding is reviewable in `terraform plan`.
  emails = {
    for component in keys(var.project_roles) :
    component => "${var.name_prefix}-${component}@${var.project_id}.iam.gserviceaccount.com"
  }

  bindings = merge([
    for component, roles in var.project_roles : {
      for role in roles : "${component}|${role}" => { component = component, role = role }
    }
  ]...)

  # Design note 089: who may impersonate which component, one grant per pair.
  impersonations = merge({}, [
    for component, members in var.impersonators : {
      for member in members : "${component}|${member}" => { component = component, member = member }
    }
  ]...)
}

resource "google_service_account" "component" {
  for_each = var.project_roles

  project      = var.project_id
  account_id   = "${var.name_prefix}-${each.key}"
  display_name = "Habitat ${each.key}"
  description  = "Workload identity of Habitat's ${each.key} component. No keys are issued."
}

resource "google_project_iam_member" "component" {
  for_each = local.bindings

  project = var.project_id
  role    = each.value.role
  member  = "serviceAccount:${local.emails[each.value.component]}"

  depends_on = [google_service_account.component]
}

# Design note 089: people who may mint a component's tokens, on its service account alone.
# The local agentgateway's credentials impersonate the gateway this way, so only the gateway's
# identity calls models, as on Cloud Run.
resource "google_service_account_iam_member" "impersonator" {
  for_each = local.impersonations

  service_account_id = "projects/${var.project_id}/serviceAccounts/${local.emails[each.value.component]}"
  role               = "roles/iam.serviceAccountTokenCreator"
  member             = each.value.member

  depends_on = [google_service_account.component]
}
