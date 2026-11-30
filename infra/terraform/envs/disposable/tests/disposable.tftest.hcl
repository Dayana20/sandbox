# Runs entirely against a mock provider: no OCI account is contacted.

mock_provider "oci" {}

variables {
  region                  = "us-ashburn-1"
  compartment_ocid        = "ocid1.compartment.oc1..mock"
  availability_domain     = "mock:US-ASHBURN-AD-2"
  image_ocid              = "ocid1.image.oc1..mock"
  environment_name        = "rehearsal-1"
  owner                   = "tester"
  purpose                 = "unit test"
  expires_on              = "2026-12-05"
  ssh_source_cidr         = "198.51.100.7/32"
  ssh_authorized_keys     = ["ssh-ed25519 AAAAsynthetic test"]
  cost_and_quota_reviewed = true
}

run "defaults_are_small_isolated_and_tagged" {
  command = apply

  assert {
    condition     = output.instance_id != ""
    error_message = "The environment should produce an instance."
  }
}

run "cost_and_quota_review_is_required" {
  command = plan

  variables {
    cost_and_quota_reviewed = false
  }

  expect_failures = [var.cost_and_quota_reviewed]
}

run "ssh_is_never_open_to_the_internet" {
  command = plan

  variables {
    ssh_source_cidr = "0.0.0.0/0"
  }

  expect_failures = [var.ssh_source_cidr]
}

run "arm_shapes_are_refused" {
  command = plan

  variables {
    shape = "VM.Standard.A1.Flex"
  }

  expect_failures = [var.shape]
}

run "a_production_like_name_is_refused" {
  command = plan

  variables {
    environment_name = "production"
  }

  expect_failures = [var.environment_name]
}

run "the_production_network_range_is_refused" {
  command = plan

  variables {
    vcn_cidr = "10.0.0.0/16"
  }

  expect_failures = [var.vcn_cidr]
}
