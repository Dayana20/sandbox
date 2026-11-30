variable "compartment_ocid" {
  type = string
}

variable "availability_domain" {
  type = string
}

variable "name" {
  type = string
}

variable "subnet_id" {
  type = string
}

variable "shape" {
  type = string
}

variable "ocpus" {
  description = "Required for Flex shapes, null otherwise."
  type        = number
  default     = null
}

variable "memory_gbs" {
  description = "Required for Flex shapes, null otherwise."
  type        = number
  default     = null
}

variable "image_ocid" {
  type = string
}

variable "boot_volume_gbs" {
  type = number
}

variable "ssh_authorized_keys" {
  description = "Public keys only."
  type        = list(string)
}

variable "user_data_base64" {
  type = string
}

variable "tags" {
  type = map(string)
}
