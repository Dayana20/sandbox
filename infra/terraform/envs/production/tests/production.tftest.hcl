# Runs entirely against a mock provider: no OCI account is contacted.

mock_provider "oci" {
  mock_resource "oci_core_vcn" {
    defaults = {
      id                       = "ocid1.vcn.oc1..mock"
      default_route_table_id   = "ocid1.routetable.oc1..mock"
      default_security_list_id = "ocid1.securitylist.oc1..mock"
    }
  }

  mock_resource "oci_core_subnet" {
    defaults = {
      id = "ocid1.subnet.oc1..mock"
    }
  }

  mock_resource "oci_core_instance" {
    defaults = {
      public_ip  = "203.0.113.10"
      private_ip = "10.0.1.10"
    }
  }
}

variables {
  region                       = "us-ashburn-1"
  compartment_ocid             = "ocid1.tenancy.oc1..mock"
  network_ownership_confirmed  = true
  security_list_is_vcn_default = true
  availability_domain          = "mock:US-ASHBURN-AD-2"
  fault_domain                 = "FAULT-DOMAIN-1"
  source_image_ocid            = "ocid1.image.oc1..original"
  expected_public_ip           = "203.0.113.10"
  expected_private_ip          = "10.0.1.10"
}

# Stands in for the imported state; the later runs plan against it.
run "mock_existing_infrastructure" {
  command = apply

  assert {
    condition     = length(oci_core_default_security_list.this) == 1 && length(oci_core_security_list.this) == 0
    error_message = "Exactly one security list resource must be used."
  }

  assert {
    condition = toset(flatten([
      for rule in oci_core_default_security_list.this[0].ingress_security_rules :
      [for options in rule.tcp_options : options.min]
    ])) == toset([22, 80, 443])
    error_message = "Only 22, 80 and 443 may be open."
  }
}

run "a_different_image_fails_the_plan_instead_of_replacing_the_boot_volume" {
  command = plan

  variables {
    source_image_ocid = "ocid1.image.oc1..different"
  }

  expect_failures = [oci_core_instance.api]
}

run "an_unexpected_public_ip_fails_the_plan" {
  command = plan

  variables {
    expected_public_ip = "203.0.113.99"
  }

  expect_failures = [oci_core_instance.api]
}

run "network_ownership_must_be_confirmed" {
  command = plan

  variables {
    network_ownership_confirmed = false
  }

  expect_failures = [var.network_ownership_confirmed]
}
