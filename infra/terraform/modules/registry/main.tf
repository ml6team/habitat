# Docker repository for the Habitat, gateway and sandbox images. Tags are immutable;
# deployments reference digests.
resource "google_artifact_registry_repository" "images" {
  project       = var.project_id
  location      = var.region
  repository_id = var.repository_id
  format        = "DOCKER"
  description   = "Habitat container images, referenced by digest."
  labels        = merge(var.labels, { app = "habitat", managed-by = "terraform", component = "registry" })

  docker_config {
    immutable_tags = true
  }
}
