variable "region" {
  type = string
}

variable "oci_config_profile" {
  type    = string
  default = "DEFAULT"
}

variable "oci_auth" {
  type    = string
  default = "APIKey"

  validation {
    condition     = contains(["APIKey", "SecurityToken"], var.oci_auth)
    error_message = "Use APIKey or SecurityToken with an operator profile."
  }
}

variable "compartment_ocid" {
  description = "A separate compartment is strongly preferred over the one holding production."
  type        = string
}

variable "availability_domain" {
  type = string
}

variable "cost_and_quota_reviewed" {
  description = "Set to true only after checking remaining Free Tier quota and expected cost for this run."
  type        = bool

  validation {
    condition     = var.cost_and_quota_reviewed
    error_message = "Review quotas and cost before creating anything (see README)."
  }
}

variable "environment_name" {
  description = "Unique short name, used in every resource name."
  type        = string

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,18}[a-z0-9]$", var.environment_name)) && !strcontains(var.environment_name, "prod")
    error_message = "Use 3 to 20 lowercase letters, digits and hyphens, and not a production name."
  }
}

variable "owner" {
  description = "Who is responsible for this environment and its teardown."
  type        = string

  validation {
    condition     = length(trimspace(var.owner)) > 0
    error_message = "Name an owner."
  }
}

variable "purpose" {
  type = string

  validation {
    condition     = length(trimspace(var.purpose)) > 0
    error_message = "State the purpose."
  }
}

variable "expires_on" {
  description = "Date by which the environment must be destroyed (YYYY-MM-DD)."
  type        = string

  validation {
    condition     = can(regex("^\\d{4}-\\d{2}-\\d{2}$", var.expires_on))
    error_message = "Use YYYY-MM-DD."
  }
}

# The release pipeline builds and accepts linux/amd64 only, so ARM (Ampere)
# shapes are not in the list.
variable "shape" {
  type    = string
  default = "VM.Standard.E2.1.Micro"

  validation {
    condition = contains(
      ["VM.Standard.E2.1.Micro", "VM.Standard.E3.Flex", "VM.Standard.E4.Flex", "VM.Standard.E5.Flex"],
      var.shape,
    )
    error_message = "Use an amd64 shape. Anything other than E2.1.Micro is billable."
  }
}

variable "ocpus" {
  type    = number
  default = null
}

variable "memory_gbs" {
  type    = number
  default = null
}

variable "image_ocid" {
  description = "An x86_64 Ubuntu 24.04 platform image in this region."
  type        = string

  validation {
    condition     = can(regex("^ocid1\\.image\\.", var.image_ocid))
    error_message = "Set an image OCID."
  }
}

variable "boot_volume_gbs" {
  type    = number
  default = 50

  validation {
    condition     = var.boot_volume_gbs >= 50 && var.boot_volume_gbs <= 100
    error_message = "Use 50 to 100 GB."
  }
}

variable "swap_size_gbs" {
  type    = number
  default = 2

  validation {
    condition     = var.swap_size_gbs >= 0 && var.swap_size_gbs <= 8 && floor(var.swap_size_gbs) == var.swap_size_gbs
    error_message = "Use a whole number from 0 to 8."
  }
}

variable "vcn_cidr" {
  type    = string
  default = "10.50.0.0/16"

  validation {
    condition     = can(cidrhost(var.vcn_cidr, 0)) && !startswith(var.vcn_cidr, "10.0.")
    error_message = "Use a valid CIDR that does not collide with production's 10.0.0.0/16."
  }
}

variable "subnet_cidr" {
  type    = string
  default = "10.50.1.0/24"

  validation {
    condition     = can(cidrhost(var.subnet_cidr, 0))
    error_message = "Use a valid CIDR inside vcn_cidr."
  }
}

variable "ssh_source_cidr" {
  description = "Your own address range for SSH, for example 198.51.100.7/32."
  type        = string

  validation {
    condition     = can(cidrhost(var.ssh_source_cidr, 0)) && try(tonumber(split("/", var.ssh_source_cidr)[1]) >= 16, false)
    error_message = "Give a CIDR of /16 or narrower; SSH is never opened to the whole internet."
  }
}

variable "gateway_source_cidr" {
  description = "Who may reach 80 and 443. Defaults to ssh_source_cidr."
  type        = string
  default     = null

  validation {
    condition     = var.gateway_source_cidr == null || can(cidrhost(var.gateway_source_cidr, 0))
    error_message = "Use a valid CIDR."
  }
}

variable "ssh_authorized_keys" {
  description = "SSH public keys for this environment. Never production's key."
  type        = list(string)

  validation {
    condition = length(var.ssh_authorized_keys) > 0 && alltrue([
      for key in var.ssh_authorized_keys : can(regex("^(ssh-ed25519|ssh-rsa|ecdsa-sha2-)", key))
    ])
    error_message = "Provide at least one SSH public key."
  }
}
