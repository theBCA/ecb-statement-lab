terraform {
  required_version = ">= 1.6"
  required_providers {
    databricks = {
      source  = "databricks/databricks"
      version = "~> 1.70"
    }
  }
  # Local state for a one-person project; a team would use a remote backend
  # (S3 + DynamoDB lock, or Terraform Cloud) so state is shared and locked.
}

# Auth comes from the environment or the Databricks CLI profile; nothing secret
# lives in this directory. Locally: `databricks auth login --host <url>` (browser
# OAuth), then `terraform plan`. In CI: DATABRICKS_CLIENT_ID / _SECRET of a
# service principal.
provider "databricks" {
  host    = var.host
  profile = var.profile
}
