output "service_url" { value = google_cloud_run_v2_service.app.uri }
output "GCP_WIF_PROVIDER" { value = google_iam_workload_identity_pool_provider.github.name }
output "GCP_DEPLOY_SA" { value = google_service_account.deploy.email }
output "uploads_bucket" { value = google_storage_bucket.uploads.name }
