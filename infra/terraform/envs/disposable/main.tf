# A disposable environment: its own network and instance, no production data or
# credentials, and nothing shared with production except, if you choose it, the
# compartment. `terraform destroy` removes all of it.

locals {
  name = "dsa-${var.environment_name}"

  tags = {
    project     = "document-storage"
    environment = var.environment_name
    owner       = var.owner
    purpose     = var.purpose
    expires_on  = var.expires_on
    managed_by  = "terraform"
  }

  infra     = "${path.module}/../../.."
  bootstrap = "${path.module}/../../bootstrap"

  user_data = templatefile("${local.bootstrap}/cloud-init.yaml.tftpl", {
    deploy_user      = "ubuntu"
    swap_size_gbs    = var.swap_size_gbs
    docker_key       = file("${local.bootstrap}/docker.asc")
    bootstrap_script = base64encode(file("${local.bootstrap}/docstore-bootstrap.sh"))
    gateway_script   = base64encode(file("${local.bootstrap}/docstore-enable-gateway.sh"))
    nginx_conf       = base64encode(file("${local.infra}/nginx/document-storage.conf"))
    reload_hook      = base64encode(file("${local.infra}/certbot/reload-nginx.sh"))
    certbot_cron     = base64encode(file("${local.infra}/certbot/docstore-certbot"))
  })
}

module "network" {
  source = "../../modules/network"

  compartment_ocid    = var.compartment_ocid
  name                = local.name
  vcn_cidr            = var.vcn_cidr
  subnet_cidr         = var.subnet_cidr
  ssh_source_cidr     = var.ssh_source_cidr
  gateway_source_cidr = coalesce(var.gateway_source_cidr, var.ssh_source_cidr)
  tags                = local.tags
}

module "compute" {
  source = "../../modules/compute"

  compartment_ocid    = var.compartment_ocid
  availability_domain = var.availability_domain
  name                = local.name
  subnet_id           = module.network.subnet_id
  shape               = var.shape
  ocpus               = var.ocpus
  memory_gbs          = var.memory_gbs
  image_ocid          = var.image_ocid
  boot_volume_gbs     = var.boot_volume_gbs
  ssh_authorized_keys = var.ssh_authorized_keys
  user_data_base64    = base64gzip(local.user_data)
  tags                = local.tags
}
