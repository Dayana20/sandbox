resource "oci_core_instance" "this" {
  compartment_id      = var.compartment_ocid
  availability_domain = var.availability_domain
  display_name        = var.name
  shape               = var.shape
  freeform_tags       = var.tags

  # `terraform destroy` must take the boot volume with it, so that teardown
  # leaves nothing behind.
  preserve_boot_volume                = false
  is_pv_encryption_in_transit_enabled = true

  dynamic "shape_config" {
    for_each = var.ocpus == null ? [] : [1]
    content {
      ocpus         = var.ocpus
      memory_in_gbs = var.memory_gbs
    }
  }

  source_details {
    source_type             = "image"
    source_id               = var.image_ocid
    boot_volume_size_in_gbs = tostring(var.boot_volume_gbs)
  }

  create_vnic_details {
    subnet_id        = var.subnet_id
    display_name     = "${var.name}-vnic"
    hostname_label   = substr(replace(var.name, "-", ""), 0, 15)
    assign_public_ip = "true"
    freeform_tags    = var.tags
  }

  instance_options {
    are_legacy_imds_endpoints_disabled = true
  }

  # Instance metadata is readable on the host. It holds public keys and a
  # bootstrap script with no secrets, and it lands in Terraform state.
  metadata = {
    ssh_authorized_keys = join("\n", var.ssh_authorized_keys)
    user_data           = var.user_data_base64
  }

  lifecycle {
    precondition {
      condition     = length(var.user_data_base64) + length(join("\n", var.ssh_authorized_keys)) < 32000
      error_message = "Instance metadata is limited to 32,000 bytes."
    }
  }
}
