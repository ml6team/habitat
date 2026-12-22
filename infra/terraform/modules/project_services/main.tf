# APIs for the experiments project. They stay enabled on destroy: disabling an API
# breaks other resources and takes minutes to undo.
resource "google_project_service" "this" {
  for_each = toset(var.services)

  project            = var.project_id
  service            = each.value
  disable_on_destroy = false
}
