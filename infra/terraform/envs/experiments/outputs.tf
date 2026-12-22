# `habitat cloud env` reads these with `terraform output -json` to write .env.
output "project_id" {
  description = "Google Cloud project id."
  value       = var.project_id
}

output "region" {
  description = "Region of the regional resources."
  value       = var.region
}

output "service_accounts" {
  description = "Service account email and IAM member per component."
  value       = module.iam.service_accounts
}

output "buckets" {
  description = "Bucket names: runs, artefacts, constitution."
  value       = module.storage.buckets
}

output "registry" {
  description = "Artifact Registry image path prefix, or null without the Cloud Run gateway."
  value       = one(module.registry[*].repository_url)
}

output "services" {
  description = "The APIs this environment enables."
  value       = module.project_services.services
}

output "gateway_service_account" {
  description = "The gateway's service account: the only identity that calls models (note 010), impersonated by the local agentgateway (note 089)."
  value       = module.iam.service_accounts["gateway"].email
}

output "adc_command" {
  description = "Writes the gateway's credentials for the local agentgateway in their own gcloud directory, leaving the person's own untouched (design note 089). `make fast-credentials` runs it."
  value       = "CLOUDSDK_CONFIG=$HOME/.config/habitat/gcloud gcloud auth application-default login --impersonate-service-account=${module.iam.service_accounts["gateway"].email}"
}

output "budget_alerts_topic" {
  description = "Pub/Sub topic that receives budget alerts."
  value       = module.budget.alerts_topic
}

output "gateway_config_secret" {
  description = "Secret that holds the rendered agentgateway configuration, or null without the Cloud Run gateway."
  value       = one(module.gateway[*].config_secret)
}

output "gateway_url" {
  description = "Internal URL of the gateway, or null before it is deployed or without the Cloud Run gateway."
  value       = var.cloud_gateway ? module.gateway[0].url : null
}

output "iam_bindings" {
  description = "Every IAM binding this environment grants, for review: terraform output -json iam_bindings."
  value = concat(
    module.iam.iam_bindings,
    module.storage.iam_bindings,
    module.budget.iam_bindings,
    flatten(module.gateway[*].iam_bindings),
  )
}
