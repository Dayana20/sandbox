output "instance_id" {
  value = oci_core_instance.api.id
}

output "public_ip" {
  description = "Ephemeral address of the primary VNIC. It is lost if the instance is replaced."
  value       = oci_core_instance.api.public_ip
}

output "private_ip" {
  value = oci_core_instance.api.private_ip
}

output "vcn_id" {
  value = oci_core_vcn.this.id
}

output "subnet_id" {
  value = oci_core_subnet.public.id
}
