variable "compartment_ocid" {
  type = string
}

variable "name" {
  description = "Unique prefix for every resource name."
  type        = string
}

variable "vcn_cidr" {
  type = string
}

variable "subnet_cidr" {
  type = string
}

variable "ssh_source_cidr" {
  description = "Only source allowed to reach SSH."
  type        = string
}

variable "gateway_source_cidr" {
  description = "Source allowed to reach the gateway ports 80 and 443."
  type        = string
}

variable "tags" {
  type = map(string)
}
