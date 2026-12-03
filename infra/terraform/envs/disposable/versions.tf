terraform {
  required_version = "~> 1.17.0"

  required_providers {
    oci = {
      source  = "oracle/oci"
      version = "~> 9.15"
    }
  }

  # State is separate from production by directory and by file. Use one file per
  # environment:
  #   terraform init -backend-config="path=<encrypted folder>/<environment>.tfstate"
  backend "local" {}
}
