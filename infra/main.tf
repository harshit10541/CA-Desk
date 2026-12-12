# Staging on Google Cloud: Cloud Run (the app), Cloud SQL Postgres 16, Secret
# Manager, a bucket for uploads, Artifact Registry, and keyless GitHub deploys.
#
#   cp terraform.tfvars.example terraform.tfvars   # fill in
#   terraform init && terraform apply
#
# After apply, create the app role's grants by running migrations (the deploy
# workflow does this), and set the GitHub repository variables from the outputs.

terraform {
  required_version = ">= 1.6"
  required_providers {
    google = { source = "hashicorp/google", version = "~> 6.0" }
    random = { source = "hashicorp/random", version = "~> 3.6" }
  }
}

provider "google" {
  project = var.project_id
  region  = var.region
}

locals {
  services = ["run.googleapis.com", "sqladmin.googleapis.com", "secretmanager.googleapis.com",
    "artifactregistry.googleapis.com", "iamcredentials.googleapis.com", "sheets.googleapis.com",
  "calendar-json.googleapis.com", "generativelanguage.googleapis.com", "storage.googleapis.com"]
  instance_conn = "${var.project_id}:${var.region}:${google_sql_database_instance.db.name}"
  socket        = "/cloudsql/${local.instance_conn}"
}

resource "google_project_service" "apis" {
  for_each           = toset(local.services)
  service            = each.value
  disable_on_destroy = false
}

# --- images -------------------------------------------------------------------------

resource "google_artifact_registry_repository" "repo" {
  repository_id = "cadesk"
  format        = "DOCKER"
  location      = var.region
  depends_on    = [google_project_service.apis]
}

# --- database -------------------------------------------------------------------------

resource "google_sql_database_instance" "db" {
  name             = "cadesk"
  database_version = "POSTGRES_16"
  region           = var.region
  settings {
    tier = var.db_tier
    backup_configuration { enabled = true }
    ip_configuration { ipv4_enabled = true } # reached only through the Cloud SQL connector
  }
  deletion_protection = true
  depends_on          = [google_project_service.apis]
}

resource "google_sql_database" "cadesk" {
  name     = "cadesk"
  instance = google_sql_database_instance.db.name
}

resource "random_password" "owner" {
  length  = 32
  special = false
}

resource "random_password" "app" {
  length  = 32
  special = false
}

# Owns the schema; used only by migrations.
resource "google_sql_user" "owner" {
  name     = "cadesk_owner"
  instance = google_sql_database_instance.db.name
  password = random_password.owner.result
}

# What the app connects as: not the table owner, so row-level security applies.
resource "google_sql_user" "app" {
  name     = "cadesk_app"
  instance = google_sql_database_instance.db.name
  password = random_password.app.result
}

# --- secrets ----------------------------------------------------------------------------

resource "random_password" "secret_key" {
  length  = 64
  special = false
}

locals {
  secrets = {
    "cadesk-secret-key"         = random_password.secret_key.result
    "cadesk-database-url"       = "postgresql://cadesk_app:${random_password.app.result}@/cadesk?host=${local.socket}"
    "cadesk-database-admin-url" = "postgresql://cadesk_owner:${random_password.owner.result}@/cadesk?host=${local.socket}"
    "cadesk-smtp-password"      = var.smtp_password
    "cadesk-gemini-api-key"     = var.gemini_api_key
    "cadesk-google-sa-key"      = var.google_service_account_key_json
  }
}

resource "google_secret_manager_secret" "s" {
  for_each  = local.secrets
  secret_id = each.key
  replication {
    auto {}
  }
  depends_on = [google_project_service.apis]
}

resource "google_secret_manager_secret_version" "v" {
  for_each    = local.secrets
  secret      = google_secret_manager_secret.s[each.key].id
  secret_data = each.value
}

# --- uploads ------------------------------------------------------------------------------

resource "google_storage_bucket" "uploads" {
  name                        = "${var.project_id}-cadesk-uploads"
  location                    = var.region
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  versioning { enabled = true }
}

# --- runtime identity ----------------------------------------------------------------------

resource "google_service_account" "run" {
  account_id   = "cadesk-run"
  display_name = "CA Desk on Cloud Run"
}

resource "google_project_iam_member" "run_sql" {
  project = var.project_id
  role    = "roles/cloudsql.client"
  member  = "serviceAccount:${google_service_account.run.email}"
}

resource "google_secret_manager_secret_iam_member" "run_secrets" {
  for_each  = local.secrets
  secret_id = google_secret_manager_secret.s[each.key].id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.run.email}"
}

resource "google_storage_bucket_iam_member" "run_uploads" {
  bucket = google_storage_bucket.uploads.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.run.email}"
}

# --- the service ------------------------------------------------------------------------------

resource "google_cloud_run_v2_service" "app" {
  name                = "cadesk-staging"
  location            = var.region
  deletion_protection = false
  ingress             = "INGRESS_TRAFFIC_ALL"

  template {
    service_account = google_service_account.run.email
    scaling {
      min_instance_count = 0
      max_instance_count = 2 # the gateway keeps per-call state in memory; see README
    }
    volumes {
      name = "cloudsql"
      cloud_sql_instance { instances = [local.instance_conn] }
    }
    volumes {
      name = "sa-key"
      secret {
        secret = google_secret_manager_secret.s["cadesk-google-sa-key"].secret_id
        items {
          version = "latest"
          path    = "key.json"
        }
      }
    }
    containers {
      image = var.image
      ports { container_port = 8080 }
      volume_mounts {
        name       = "cloudsql"
        mount_path = "/cloudsql"
      }
      volume_mounts {
        name       = "sa-key"
        mount_path = "/secrets"
      }
      dynamic "env" {
        for_each = {
          APP_ENV                     = "production"
          PUBLIC_BASE_URL             = var.public_base_url
          FIRM_ID                     = var.firm_id
          FIRM_NAME                   = var.firm_name
          SEED_DEMO                   = "false"
          TRACKER_BACKEND             = "google"
          GOOGLE_SHEET_ID             = var.google_sheet_id
          GOOGLE_SERVICE_ACCOUNT_FILE = "/secrets/key.json"
          MAIL_BACKEND                = "smtp"
          SMTP_HOST                   = var.smtp_host
          SMTP_USER                   = var.smtp_user
          MAIL_FROM                   = var.mail_from
          CALENDAR_BACKEND            = "google"
          GOOGLE_CALENDAR_ID          = var.google_calendar_id
          STORAGE_BACKEND             = "gcs"
          GCS_BUCKET                  = google_storage_bucket.uploads.name
          LLM_BACKEND                 = "gemini"
          CORS_ORIGINS                = var.public_base_url
        }
        content {
          name  = env.key
          value = env.value
        }
      }
      dynamic "env" {
        for_each = {
          SECRET_KEY     = "cadesk-secret-key"
          DATABASE_URL   = "cadesk-database-url"
          SMTP_PASSWORD  = "cadesk-smtp-password"
          GEMINI_API_KEY = "cadesk-gemini-api-key"
        }
        content {
          name = env.key
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.s[env.value].secret_id
              version = "latest"
            }
          }
        }
      }
    }
  }
  lifecycle {
    ignore_changes = [template[0].containers[0].image] # the deploy workflow sets the image
  }
  depends_on = [google_secret_manager_secret_version.v, google_secret_manager_secret_iam_member.run_secrets]
}

resource "google_cloud_run_v2_service_iam_member" "public" {
  name     = google_cloud_run_v2_service.app.name
  location = var.region
  role     = "roles/run.invoker"
  member   = "allUsers" # clients open links without a Google account; the app does its own auth
}

# --- keyless deploys from GitHub Actions -------------------------------------------------------

resource "google_iam_workload_identity_pool" "github" {
  workload_identity_pool_id = "github"
  depends_on                = [google_project_service.apis]
}

resource "google_iam_workload_identity_pool_provider" "github" {
  workload_identity_pool_id          = google_iam_workload_identity_pool.github.workload_identity_pool_id
  workload_identity_pool_provider_id = "github"
  attribute_mapping = {
    "google.subject"       = "assertion.sub"
    "attribute.repository" = "assertion.repository"
    "attribute.ref"        = "assertion.ref"
  }
  attribute_condition = "assertion.repository == '${var.github_repository}' && assertion.ref == 'refs/heads/main'"
  oidc { issuer_uri = "https://token.actions.githubusercontent.com" }
}

resource "google_service_account" "deploy" {
  account_id   = "cadesk-deploy"
  display_name = "CA Desk deploys from GitHub"
}

resource "google_service_account_iam_member" "deploy_wif" {
  service_account_id = google_service_account.deploy.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principalSet://iam.googleapis.com/${google_iam_workload_identity_pool.github.name}/attribute.repository/${var.github_repository}"
}

resource "google_project_iam_member" "deploy_roles" {
  for_each = toset(["roles/run.admin", "roles/artifactregistry.writer"])
  project  = var.project_id
  role     = each.value
  member   = "serviceAccount:${google_service_account.deploy.email}"
}

resource "google_service_account_iam_member" "deploy_acts_as_run" {
  service_account_id = google_service_account.run.name
  role               = "roles/iam.serviceAccountUser"
  member             = "serviceAccount:${google_service_account.deploy.email}"
}
