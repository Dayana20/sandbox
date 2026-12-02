# Production: adoption only.
#
# Every resource here already exists and must be imported before any plan is
# acted on. Nothing in this file may be created by Terraform. In particular, a
# "create" of a default route table or default security list does not add a
# second one: it overwrites the live rules. See README.md.
#
# Attributes the provider fills in by itself (tags, DHCP options, launch
# options, metadata, the VNIC) are deliberately not written here, so that
# adoption cannot propose changing them.

locals {
  vcn_cidr = "10.0.0.0/16"

  # TCP is protocol 6 and ICMP is protocol 1.
  ingress_rules = {
    ssh                = { protocol = "6", source = "0.0.0.0/0", port = 22, icmp_type = null, icmp_code = null }
    http               = { protocol = "6", source = "0.0.0.0/0", port = 80, icmp_type = null, icmp_code = null }
    https              = { protocol = "6", source = "0.0.0.0/0", port = 443, icmp_type = null, icmp_code = null }
    icmp_fragmentation = { protocol = "1", source = "0.0.0.0/0", port = null, icmp_type = 3, icmp_code = 4 }
    icmp_vcn           = { protocol = "1", source = local.vcn_cidr, port = null, icmp_type = 3, icmp_code = null }
  }

  security_list_id = var.security_list_is_vcn_default ? one(oci_core_default_security_list.this[*].id) : one(oci_core_security_list.this[*].id)
}

resource "oci_core_vcn" "this" {
  compartment_id = var.compartment_ocid
  cidr_blocks    = [local.vcn_cidr]
  display_name   = "document-storage-vcn"
  dns_label      = "docstorage"

  lifecycle {
    prevent_destroy = true
  }
}

resource "oci_core_internet_gateway" "this" {
  compartment_id = var.compartment_ocid
  vcn_id         = oci_core_vcn.this.id
  display_name   = "document-storage-igw"
  enabled        = true

  lifecycle {
    prevent_destroy = true
  }
}

# The VCN's own default route table, adopted rather than duplicated. Taking the
# ID from the VCN means a table that is not the default shows as a replacement.
resource "oci_core_default_route_table" "this" {
  manage_default_resource_id = oci_core_vcn.this.default_route_table_id

  route_rules {
    destination       = "0.0.0.0/0"
    destination_type  = "CIDR_BLOCK"
    network_entity_id = oci_core_internet_gateway.this.id
  }

  lifecycle {
    prevent_destroy = true
  }
}

# Exactly one of the next two resources is used (see security_list_is_vcn_default).
# Their rule blocks must stay identical.

resource "oci_core_default_security_list" "this" {
  count = var.security_list_is_vcn_default ? 1 : 0

  manage_default_resource_id = oci_core_vcn.this.default_security_list_id

  dynamic "ingress_security_rules" {
    for_each = local.ingress_rules
    content {
      protocol    = ingress_security_rules.value.protocol
      source      = ingress_security_rules.value.source
      source_type = "CIDR_BLOCK"
      stateless   = false
      description = lookup(var.ingress_rule_descriptions, ingress_security_rules.key, null)

      dynamic "tcp_options" {
        for_each = ingress_security_rules.value.port == null ? [] : [ingress_security_rules.value.port]
        content {
          min = tcp_options.value
          max = tcp_options.value
        }
      }

      dynamic "icmp_options" {
        for_each = ingress_security_rules.value.icmp_type == null ? [] : [ingress_security_rules.value]
        content {
          type = icmp_options.value.icmp_type
          code = icmp_options.value.icmp_code
        }
      }
    }
  }

  egress_security_rules {
    protocol         = "all"
    destination      = "0.0.0.0/0"
    destination_type = "CIDR_BLOCK"
    stateless        = false
    description      = var.egress_rule_description
  }

  lifecycle {
    prevent_destroy = true
  }
}

resource "oci_core_security_list" "this" {
  count = var.security_list_is_vcn_default ? 0 : 1

  compartment_id = var.compartment_ocid
  vcn_id         = oci_core_vcn.this.id

  dynamic "ingress_security_rules" {
    for_each = local.ingress_rules
    content {
      protocol    = ingress_security_rules.value.protocol
      source      = ingress_security_rules.value.source
      source_type = "CIDR_BLOCK"
      stateless   = false
      description = lookup(var.ingress_rule_descriptions, ingress_security_rules.key, null)

      dynamic "tcp_options" {
        for_each = ingress_security_rules.value.port == null ? [] : [ingress_security_rules.value.port]
        content {
          min = tcp_options.value
          max = tcp_options.value
        }
      }

      dynamic "icmp_options" {
        for_each = ingress_security_rules.value.icmp_type == null ? [] : [ingress_security_rules.value]
        content {
          type = icmp_options.value.icmp_type
          code = icmp_options.value.icmp_code
        }
      }
    }
  }

  egress_security_rules {
    protocol         = "all"
    destination      = "0.0.0.0/0"
    destination_type = "CIDR_BLOCK"
    stateless        = false
    description      = var.egress_rule_description
  }

  lifecycle {
    prevent_destroy = true
  }
}

resource "oci_core_subnet" "public" {
  compartment_id             = var.compartment_ocid
  vcn_id                     = oci_core_vcn.this.id
  cidr_block                 = "10.0.1.0/24"
  display_name               = "document-storage-public"
  dns_label                  = "documentstorage"
  prohibit_public_ip_on_vnic = false
  route_table_id             = oci_core_default_route_table.this.id
  security_list_ids          = [local.security_list_id]

  lifecycle {
    prevent_destroy = true
  }
}

# The boot volume is part of this resource and is never declared on its own.
#
# There is no create_vnic_details block on purpose. After an import the provider
# leaves assign_private_dns_record empty, and writing it would force the VM to
# be replaced. Leaving the block out also means no plan can unassign or move the
# ephemeral public IP. The postconditions check the addresses instead.
resource "oci_core_instance" "api" {
  availability_domain = var.availability_domain
  compartment_id      = var.compartment_ocid
  display_name        = "document-storage-api"
  fault_domain        = var.fault_domain
  shape               = "VM.Standard.E2.1.Micro"

  source_details {
    source_type             = "image"
    source_id               = var.source_image_ocid
    boot_volume_size_in_gbs = "50"
  }

  instance_options {
    are_legacy_imds_endpoints_disabled = true
  }

  lifecycle {
    prevent_destroy = true

    # One attribute only. The provider applies a new source_id by replacing the
    # boot volume in place, which prevent_destroy does not stop. Ignoring it
    # means Terraform never proposes that; the first postcondition still fails
    # the plan if the real image differs from the declared one.
    ignore_changes = [source_details[0].source_id]

    postcondition {
      condition     = self.source_details[0].source_id == var.source_image_ocid
      error_message = "The instance's source image differs from source_image_ocid. Correct the variable; never change the instance to match."
    }

    postcondition {
      condition     = self.public_ip == var.expected_public_ip
      error_message = "The instance's public IP differs from expected_public_ip."
    }

    postcondition {
      condition     = self.private_ip == var.expected_private_ip
      error_message = "The instance's private IP differs from expected_private_ip."
    }
  }
}
