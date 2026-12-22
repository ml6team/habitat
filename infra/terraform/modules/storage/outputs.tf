output "buckets" {
  description = "Bucket name per purpose: runs, artefacts, constitution."
  value       = { for key, b in google_storage_bucket.this : key => b.name }
}

output "iam_bindings" {
  description = "Bucket-level bindings this module grants, for review and tests."
  value = [
    for g in google_storage_bucket_iam_member.grant : { resource = "bucket:${g.bucket}", role = g.role, member = g.member }
  ]
}
