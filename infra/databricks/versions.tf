# Unity Catalog grants generated from approved ODRL agreements.
# Only *.auto.tf.json in this folder is generated (render/render.py) – never edit it by hand.
terraform {
  required_version = ">= 1.8.0"
  required_providers {
    databricks = {
      source  = "databricks/databricks"
      version = "~> 1.70"
    }
  }
  # State: local for a laptop demo. The pipeline writes backend_override.tf (azurerm / s3 / gcs)
  # so state is shared and locked in CI. See scripts/pipeline.sh.
}

# Authentication comes from the environment (no secrets in code):
#   DATABRICKS_HOST + DATABRICKS_CLIENT_ID + DATABRICKS_CLIENT_SECRET   (OAuth M2M service principal, recommended)
#   or DATABRICKS_HOST + DATABRICKS_TOKEN                              (PAT, demo only)
provider "databricks" {}
