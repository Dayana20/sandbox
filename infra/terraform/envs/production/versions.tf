terraform {
  required_version = "~> 1.17.0"

  required_providers {
    oci = {
      source  = "oracle/oci"
      version = "~> 9.15"
    }
  }

  # Local state. Choose an encrypted location at init time:
  #   terraform init -backend-config="path=<encrypted folder>/production.tfstate"
  backend "local" {}
}
