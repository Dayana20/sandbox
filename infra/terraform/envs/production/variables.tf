variable "region" {
  description = "OCI region of the existing deployment."
  type        = string
}

variable "oci_config_profile" {
  description = "Profile name in the operator's ~/.oci/config."
  type        = string
  default     = "DEFAULT"
}

variable "oci_auth" {
  description = "Provider authentication method."
  type        = string
  default     = "APIKey"

  validation {
    condition     = contains(["APIKey", "SecurityToken"], var.oci_auth)
    error_message = "Use APIKey or SecurityToken with an operator profile."
  }
}

variable "compartment_ocid" {
  description = "Existing compartment that holds production. It is the root compartment, so this is the tenancy OCID."
  type        = string

  validation {
    condition     = can(regex("^ocid1\\.(tenancy|compartment)\\.", var.compartment_ocid))
    error_message = "Set the existing compartment or tenancy OCID."
  }
}

variable "network_ownership_confirmed" {
  description = "True only after an owner confirms that the VCN, gateway, route table, security list and subnet are used by this application alone."
  type        = bool

  validation {
    condition     = var.network_ownership_confirmed
    error_message = "Confirm network ownership first. Shared network resources must be data sources instead (see README)."
  }
}

variable "security_list_is_vcn_default" {
  description = "True if the subnet's security list is the VCN's default security list. Check in the console; there is deliberately no default."
  type        = bool
}

variable "availability_domain" {
  description = "Availability domain of the existing instance, including the tenancy prefix."
  type        = string
}

variable "fault_domain" {
  description = "Fault domain of the existing instance, for example FAULT-DOMAIN-1."
  type        = string
}

variable "source_image_ocid" {
  description = "Image the existing instance was launched from. Changing it would replace the boot volume."
  type        = string

  validation {
    condition     = can(regex("^ocid1\\.image\\.", var.source_image_ocid))
    error_message = "Set the existing source image OCID."
  }
}

variable "expected_public_ip" {
  description = "Existing ephemeral public IP. It is checked, never managed."
  type        = string
}

variable "expected_private_ip" {
  description = "Existing primary private IP. It is checked, never managed."
  type        = string
}

variable "ingress_rule_descriptions" {
  description = "Descriptions already set on the existing ingress rules, keyed ssh, http, https, icmp_fragmentation, icmp_vcn. Leave a key out if the rule has none."
  type        = map(string)
  default     = {}

  validation {
    condition = alltrue([
      for key in keys(var.ingress_rule_descriptions) :
      contains(["ssh", "http", "https", "icmp_fragmentation", "icmp_vcn"], key)
    ])
    error_message = "Unknown ingress rule key."
  }
}

variable "egress_rule_description" {
  description = "Description already set on the existing egress rule, if any."
  type        = string
  default     = null
}
