provider "oci" {
  region              = var.region
  config_file_profile = var.oci_config_profile
  auth                = var.oci_auth
}
