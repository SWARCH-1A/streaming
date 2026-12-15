output "nodes" {
  description = "Inventory consumed by infra/cloud/deploy.py"
  value = {
    for name, instance in aws_instance.node : name => {
      id         = instance.id
      private_ip = instance.private_ip
      public_ip  = try(aws_eip.entry[name].public_ip, instance.public_ip)
      public_dns = try(aws_eip.entry[name].public_dns, instance.public_dns)
      # Stable IP origin; public IP certificates avoid depending on dynamic DNS.
      public_host = try(aws_eip.entry[name].public_ip, instance.public_dns)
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

output "image_repositories" {
  value = { for name, repo in aws_ecr_repository.application : name => repo.repository_url }
}

output "public_security_groups" {
  value = { for name, group in aws_security_group.public : name => group.id }
}

output "node_security_group" {
  value = aws_security_group.nodes.id
}

output "generator_client_ips" {
  value = var.nodes_enabled ? concat([aws_instance.node["load-http"].private_ip], sort(tolist(aws_instance.node["load-http"].secondary_private_ips))) : []
}
