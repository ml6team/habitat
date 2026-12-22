output "service_accounts" {
  description = "Service account email and IAM member per component."
  value = {
    for component, email in local.emails : component => {
      email  = email
      member = "serviceAccount:${email}"
    }
  }
}

output "iam_bindings" {
  description = "Bindings this module grants, for review and tests: project roles, and token creation on a component's service account (note 089)."
  value = concat(
    [for b in google_project_iam_member.component : { resource = "project", role = b.role, member = b.member }],
    [
      for key, b in google_service_account_iam_member.impersonator : {
        resource = "serviceAccount:${local.emails[local.impersonations[key].component]}"
        role     = b.role
        member   = b.member
      }
    ],
  )
}
