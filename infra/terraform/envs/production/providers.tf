# Authentication comes from the operator's own OCI profile. No key, token or
# password is ever a Terraform variable.
provider "oci" {
  region              = var.region
  config_file_profile = var.oci_config_profile
  auth                = var.oci_auth
}
