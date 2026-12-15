terraform {
  required_version = ">= 1.6"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }
}

provider "aws" {
  region  = var.region
  profile = var.aws_profile
  default_tags {
    tags = {
      Project      = "vault-tv"
      Stage        = "p4"
      SourceSha    = var.source_sha
      Installation = var.resource_prefix
    }
  }
}

locals {
  topology = jsondecode(file("${path.module}/../topology.json"))
  nodes    = local.topology.nodes
  public = merge([
    for name, node in local.nodes : {
      for port in node.public_ports : "${name}-${port}" => { node = name, port = port }
    }
  ]...)
}

data "aws_vpc" "default" {
  default = true
}

data "aws_subnet" "selected" {
  vpc_id            = data.aws_vpc.default.id
  availability_zone = var.availability_zone
  default_for_az    = true
}

data "aws_ami" "ubuntu" {
  most_recent = true
  owners      = ["099720109477"] # Canonical
  filter {
    name   = "name"
    values = ["ubuntu/images/hvm-ssd-gp3/ubuntu-noble-24.04-amd64-server-*"]
  }
  filter {
    name   = "state"
    values = ["available"]
  }
}

data "aws_ec2_instance_type" "selected" {
  for_each      = toset([for node in values(local.nodes) : lookup(node, "instance_type", local.topology.instance_type)])
  instance_type = each.key
}

resource "aws_key_pair" "operator" {
  key_name   = var.resource_prefix
  public_key = var.ssh_public_key
}

# Nodes talk to each other freely (Docker Swarm control plane and overlay networks).
# The application's own segmentation lives in the overlay networks, as in the local profile.
resource "aws_security_group" "nodes" {
  name        = "${var.resource_prefix}-nodes"
  description = "Vault TV P4 nodes"
  vpc_id      = data.aws_vpc.default.id

  ingress {
    description = "Node to node (Swarm and overlay)"
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    self        = true
  }

  ingress {
    description = "SSH from operators"
    from_port   = 22
    to_port     = 22
    protocol    = "tcp"
    cidr_blocks = var.admin_cidrs
  }

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

# Only the WAF (HTTPS) and MediaMTX (RTMPS) entries are published to clients.
resource "aws_security_group" "public" {
  for_each    = local.nodes
  name        = "${var.resource_prefix}-${each.key}"
  description = "Vault TV public entry on ${each.key}"
  vpc_id      = data.aws_vpc.default.id

  dynamic "ingress" {
    for_each = each.value.public_ports
    content {
      description = "Client entry"
      from_port   = ingress.value
      to_port     = ingress.value
      protocol    = "tcp"
      cidr_blocks = var.public_cidrs
    }
  }
}

resource "aws_instance" "node" {
  for_each                    = var.nodes_enabled ? local.nodes : {}
  ami                         = var.ami_id != null ? var.ami_id : data.aws_ami.ubuntu.id
  instance_type               = lookup(each.value, "instance_type", local.topology.instance_type)
  subnet_id                   = data.aws_subnet.selected.id
  key_name                    = aws_key_pair.operator.key_name
  vpc_security_group_ids      = [aws_security_group.nodes.id, aws_security_group.public[each.key].id]
  associate_public_ip_address = true
  # Independent real client addresses for the dedicated stress generator; A1/A2
  # keep using its primary address. No request header is used to impersonate IPs.
  secondary_private_ips = each.key == "load-http" && var.generator_client_ips > 1 ? [
    for i in range(var.generator_client_ips - 1) : cidrhost(data.aws_subnet.selected.cidr_block, var.generator_ip_offset + i)
  ] : null
  user_data = templatefile("${path.module}/user_data.sh.tftpl", {
    hostname        = "vault-${each.key}"
    repo            = var.repository
    session_minutes = var.session_hours * 60
  })
  user_data_replace_on_change          = false
  instance_initiated_shutdown_behavior = "stop"

  metadata_options {
    http_tokens = "required"
  }

  root_block_device {
    volume_type = "gp3"
    volume_size = var.root_volume_gb
  }

  lifecycle {
    precondition {
      condition     = length(local.nodes) <= var.max_nodes && sum([for node in values(local.nodes) : data.aws_ec2_instance_type.selected[lookup(node, "instance_type", local.topology.instance_type)].default_vcpus]) <= var.max_total_vcpus
      error_message = "Topology exceeds the authorized node/vCPU budget. Review max_nodes and max_total_vcpus before provisioning."
    }
  }

  tags = {
    Name = "vault-${each.key}"
    Role = each.key
  }
}

resource "aws_ecr_repository" "application" {
  for_each             = toset(["core", "chat", "live", "mediamtx", "notifications", "web", "gateway", "minio", "vod", "audit", "waf-relay"])
  name                 = "vault-tv/p4/${each.key}"
  image_tag_mutability = "IMMUTABLE"
  image_scanning_configuration { scan_on_push = true }
}

# Stable public addresses for the entries. They are kept when the nodes are removed
# (nodes_enabled = false), so the public names, the certificate and the mobile endpoint survive.
resource "aws_eip" "entry" {
  for_each = { for name, node in local.nodes : name => node if length(node.public_ports) > 0 }
  domain   = "vpc"
  tags = {
    Name = "vault-${each.key}"
  }
}

resource "aws_eip_association" "entry" {
  for_each      = var.nodes_enabled ? aws_eip.entry : {}
  allocation_id = each.value.id
  instance_id   = aws_instance.node[each.key].id
}
