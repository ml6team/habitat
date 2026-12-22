# agentgateway on Cloud Run: internal ingress, its own service account, configuration
# from Secret Manager, and an OpenTelemetry Collector sidecar exporting to Cloud Trace
# and Cloud Logging. Habitat renders the configuration per workspace and adds it as a
# secret version; Terraform owns the infrastructure, not the routes.
locals {
  labels = merge(var.labels, { app = "habitat", managed-by = "terraform", component = "gateway" })

  collector_config = yamlencode({
    receivers = {
      otlp = { protocols = { grpc = { endpoint = "localhost:4317" }, http = { endpoint = "localhost:4318" } } }
    }
    processors = {
      memory_limiter    = { check_interval = "1s", limit_percentage = 80, spike_limit_percentage = 20 }
      resourcedetection = { detectors = ["env", "gcp"], timeout = "2s" }
      batch             = {}
    }
    exporters = { googlecloud = {} }
    service = {
      pipelines = {
        traces = { receivers = ["otlp"], processors = ["memory_limiter", "resourcedetection", "batch"], exporters = ["googlecloud"] }
        logs   = { receivers = ["otlp"], processors = ["memory_limiter", "resourcedetection", "batch"], exporters = ["googlecloud"] }
      }
    }
  })
}

resource "google_secret_manager_secret" "config" {
  project   = var.project_id
  secret_id = "${var.name_prefix}-gateway-config"
  labels    = local.labels

  replication {
    user_managed {
      replicas {
        location = var.region
      }
    }
  }
}

resource "google_secret_manager_secret_iam_member" "config_access" {
  project   = var.project_id
  secret_id = google_secret_manager_secret.config.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${var.service_account_email}"
}

resource "google_secret_manager_secret_iam_member" "env_access" {
  for_each = var.secret_env

  project   = var.project_id
  secret_id = each.value
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${var.service_account_email}"
}

resource "google_cloud_run_v2_service" "gateway" {
  count = var.deploy ? 1 : 0

  project              = var.project_id
  name                 = "${var.name_prefix}-gateway"
  location             = var.region
  ingress              = "INGRESS_TRAFFIC_INTERNAL_ONLY"
  invoker_iam_disabled = false
  deletion_protection  = false
  labels               = local.labels

  template {
    service_account = var.service_account_email
    labels          = local.labels

    scaling {
      min_instance_count = 0
      max_instance_count = var.max_instances
    }

    containers {
      name  = "agentgateway"
      image = var.image
      args  = ["-f", "/config/config.yaml"]

      ports {
        container_port = var.container_port
      }

      resources {
        limits = { cpu = "1", memory = "512Mi" }
      }

      volume_mounts {
        name       = "config"
        mount_path = "/config"
      }

      dynamic "env" {
        for_each = var.secret_env
        content {
          name = env.key
          value_source {
            secret_key_ref {
              secret  = env.value
              version = "latest"
            }
          }
        }
      }
    }

    containers {
      name  = "otel-collector"
      image = var.collector_image
      args  = ["--config=env:OTELCOL_CONFIG"]

      env {
        name  = "OTELCOL_CONFIG"
        value = local.collector_config
      }

      resources {
        limits = { cpu = "1", memory = "256Mi" }
      }
    }

    volumes {
      name = "config"
      secret {
        secret = google_secret_manager_secret.config.secret_id
        items {
          version = "latest"
          path    = "config.yaml"
        }
      }
    }
  }

  depends_on = [google_secret_manager_secret_iam_member.config_access]
}

resource "google_cloud_run_v2_service_iam_member" "invoker" {
  for_each = var.deploy ? var.invokers : {}

  project  = var.project_id
  location = var.region
  name     = google_cloud_run_v2_service.gateway[0].name
  role     = "roles/run.invoker"
  member   = each.value
}
