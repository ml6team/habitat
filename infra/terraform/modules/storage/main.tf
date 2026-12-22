# Buckets for run logs, content-addressed artefacts and the human-owned constitution.
locals {
  buckets = toset(["runs", "artefacts", "constitution"])
  labels  = merge(var.labels, { app = "habitat", managed-by = "terraform", component = "storage" })

  grants = merge(
    { for name, m in var.writers.runs : "runs|objectAdmin|${name}" => { bucket = "runs", role = "roles/storage.objectAdmin", member = m } },
    { for name, m in var.writers.artefacts : "artefacts|objectAdmin|${name}" => { bucket = "artefacts", role = "roles/storage.objectAdmin", member = m } },
    { for name, m in var.readers.runs : "runs|objectViewer|${name}" => { bucket = "runs", role = "roles/storage.objectViewer", member = m } },
    { for name, m in var.readers.artefacts : "artefacts|objectViewer|${name}" => { bucket = "artefacts", role = "roles/storage.objectViewer", member = m } },
    { for m in var.constitution_writers : "constitution|objectAdmin|${m}" => { bucket = "constitution", role = "roles/storage.objectAdmin", member = m } },
    { for name, m in var.constitution_readers : "constitution|objectViewer|${name}" => { bucket = "constitution", role = "roles/storage.objectViewer", member = m } },
  )
}

resource "google_storage_bucket" "this" {
  for_each = local.buckets

  project                     = var.project_id
  name                        = "${var.project_id}-${var.name_prefix}-${each.key}"
  location                    = var.location
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = var.force_destroy
  labels                      = merge(local.labels, { bucket = each.key })

  versioning {
    enabled = true
  }
}

resource "google_storage_bucket_iam_member" "grant" {
  for_each = local.grants

  bucket = google_storage_bucket.this[each.value.bucket].name
  role   = each.value.role
  member = each.value.member
}
