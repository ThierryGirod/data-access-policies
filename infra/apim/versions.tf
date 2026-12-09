# Optional second publication channel: Azure API Management subscriptions for the REST output port.
# Applied only when APIM_ENABLED=true (scripts/pipeline.sh).
terraform {
  required_version = ">= 1.8.0"
  required_providers {
    azurerm = {
      source  = "hashicorp/azurerm"
      version = "~> 4.0"
    }
  }
}

# ARM_CLIENT_ID / ARM_CLIENT_SECRET / ARM_TENANT_ID / ARM_SUBSCRIPTION_ID from the environment (or OIDC in CI)
provider "azurerm" {
  features {}
}

# Subscription keys are created in APIM; consumers retrieve them in the developer portal.
