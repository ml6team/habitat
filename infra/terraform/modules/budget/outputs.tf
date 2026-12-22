output "alerts_topic" {
  description = "Pub/Sub topic id that receives budget notifications."
  value       = google_pubsub_topic.alerts.id
}

output "iam_bindings" {
  description = "Bindings this module grants, for review and tests."
  value = [{
    resource = "topic:${google_pubsub_topic.alerts.name}"
    role     = google_pubsub_topic_iam_member.budget_publisher.role
    member   = google_pubsub_topic_iam_member.budget_publisher.member
  }]
}
