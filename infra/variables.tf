variable "project_id" { type = string }
variable "region" {
  type    = string
  default = "asia-south1" # Mumbai
}
variable "image" {
  type        = string
  description = "First image to deploy; later deploys come from the GitHub workflow."
  default     = "us-docker.pkg.dev/cloudrun/container/hello"
}
variable "db_tier" {
  type    = string
  default = "db-f1-micro"
}
variable "public_base_url" { type = string }
variable "firm_id" { type = string }
variable "firm_name" { type = string }
variable "github_repository" {
  type        = string
  description = "owner/repo allowed to deploy"
}
variable "google_sheet_id" { type = string }
variable "google_calendar_id" { type = string }
variable "smtp_host" { type = string }
variable "smtp_user" { type = string }
variable "mail_from" { type = string }
variable "smtp_password" {
  type      = string
  sensitive = true
}
variable "gemini_api_key" {
  type      = string
  sensitive = true
}
variable "google_service_account_key_json" {
  type        = string
  sensitive   = true
  description = "JSON key of the service account the sheet and calendar are shared with."
}
