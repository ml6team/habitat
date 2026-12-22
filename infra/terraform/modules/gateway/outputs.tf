output "config_secret" {
  description = "Secret id that holds the rendered agentgateway configuration."
  value       = google_secret_manager_secret.config.id
}

output "url" {
  description = "Internal URL of the gateway, or null before the service is deployed."
  value       = var.deploy ? google_cloud_run_v2_service.gateway[0].uri : null
}

output "iam_bindings" {
  description = "Bindings this module grants, for review and tests."
  value = concat(
    [{ resource = "secret:${google_secret_manager_secret.config.secret_id}", role = google_secret_manager_secret_iam_member.config_access.role, member = google_secret_manager_secret_iam_member.config_access.member }],
    [for s in google_secret_manager_secret_iam_member.env_access : { resource = "secret:${s.secret_id}", role = s.role, member = s.member }],
    [for i in google_cloud_run_v2_service_iam_member.invoker : { resource = "run:${i.name}", role = i.role, member = i.member }],
  )
}
