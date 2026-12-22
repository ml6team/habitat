output "repository_url" {
  description = "Image path prefix, e.g. europe-west4-docker.pkg.dev/<project>/habitat."
  value       = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.images.repository_id}"
}
