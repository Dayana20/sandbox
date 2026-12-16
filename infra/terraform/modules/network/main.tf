# An isolated network for a disposable environment. It owns its route table and
# security list, so nothing here depends on another environment.

locals {
  # OCI DNS labels are at most 15 letters and digits.
  dns_label = substr(replace(var.name, "-", ""), 0, 15)

  # The only ports ever opened: SSH and the Nginx gateway. The API (8000), a
  # database and an agent service stay private.
  tcp_ingress = {
    ssh   = { port = 22, source = var.ssh_source_cidr }
    http  = { port = 80, source = var.gateway_source_cidr }
    https = { port = 443, source = var.gateway_source_cidr }
  }
}

resource "oci_core_vcn" "this" {
  compartment_id = var.compartment_ocid
  cidr_blocks    = [var.vcn_cidr]
  display_name   = "${var.name}-vcn"
  dns_label      = local.dns_label
  freeform_tags  = var.tags
}

resource "oci_core_internet_gateway" "this" {
  compartment_id = var.compartment_ocid
  vcn_id         = oci_core_vcn.this.id
  display_name   = "${var.name}-igw"
  enabled        = true
  freeform_tags  = var.tags
}

resource "oci_core_route_table" "this" {
  compartment_id = var.compartment_ocid
  vcn_id         = oci_core_vcn.this.id
  display_name   = "${var.name}-routes"
  freeform_tags  = var.tags

  route_rules {
    destination       = "0.0.0.0/0"
    destination_type  = "CIDR_BLOCK"
    network_entity_id = oci_core_internet_gateway.this.id
  }
}

resource "oci_core_security_list" "this" {
  compartment_id = var.compartment_ocid
  vcn_id         = oci_core_vcn.this.id
  display_name   = "${var.name}-security"
  freeform_tags  = var.tags

  dynamic "ingress_security_rules" {
    for_each = local.tcp_ingress
    content {
      protocol    = "6" # TCP
      source      = ingress_security_rules.value.source
      stateless   = false
      description = ingress_security_rules.key

      tcp_options {
        min = ingress_security_rules.value.port
        max = ingress_security_rules.value.port
      }
    }
  }

  # Path MTU discovery.
  ingress_security_rules {
    protocol    = "1" # ICMP
    source      = "0.0.0.0/0"
    stateless   = false
    description = "path mtu discovery"

    icmp_options {
      type = 3
      code = 4
    }
  }

  egress_security_rules {
    protocol    = "all"
    destination = "0.0.0.0/0"
    stateless   = false
  }
}

resource "oci_core_subnet" "this" {
  compartment_id             = var.compartment_ocid
  vcn_id                     = oci_core_vcn.this.id
  cidr_block                 = var.subnet_cidr
  display_name               = "${var.name}-subnet"
  dns_label                  = "public"
  prohibit_public_ip_on_vnic = false
  route_table_id             = oci_core_route_table.this.id
  security_list_ids          = [oci_core_security_list.this.id]
  freeform_tags              = var.tags
}
