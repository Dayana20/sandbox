output "instance_id" {
  value = module.compute.instance_id
}

output "public_ip" {
  value = module.compute.public_ip
}

output "private_ip" {
  value = module.compute.private_ip
}

output "subnet_id" {
  value = module.network.subnet_id
}

output "ssh_command" {
  value = "ssh ubuntu@${module.compute.public_ip}"
}
