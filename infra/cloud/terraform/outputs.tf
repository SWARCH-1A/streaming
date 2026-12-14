output "nodes" {
  description = "Inventory consumed by infra/cloud/deploy.py"
  value = {
    for name, instance in aws_instance.node : name => {
      id         = instance.id
      private_ip = instance.private_ip
      public_ip  = try(aws_eip.entry[name].public_ip, instance.public_ip)
      public_dns = try(aws_eip.entry[name].public_dns, instance.public_dns)
      # Public name that resolves to the Elastic IP (sslip.io), used for the origin and its certificate.
      public_host = try("${replace(aws_eip.entry[name].public_ip, ".", "-")}.sslip.io", instance.public_dns)
    }
  }
}

output "aws" {
  description = "Profile and region deploy.py uses to read the current node addresses"
  value = {
    profile = var.aws_profile
    region  = var.region
  }
}
