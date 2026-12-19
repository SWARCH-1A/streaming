variable "region" {
  type    = string
  default = "us-east-2"
}

variable "availability_zone" {
  type    = string
  default = "us-east-2a"
}

variable "ami_id" {
  description = "Pin the deployed Ubuntu AMI after first provisioning to avoid replacements on a later plan"
  type        = string
  default     = null
  validation {
    condition     = var.ami_id == null || can(regex("^ami-[0-9a-f]+$", var.ami_id))
    error_message = "ami_id must be null or an EC2 AMI identifier in the selected region."
  }
}

variable "aws_profile" {
  description = "AWS CLI profile that assumes the team Terraform role"
  type        = string
  default     = "vault-tv-terraform"
}

variable "ssh_public_key" {
  description = "Operator SSH public key (the private key never leaves the operator machine)"
  type        = string
}

variable "admin_cidrs" {
  description = "Addresses allowed to reach SSH on the nodes"
  type        = list(string)
}

variable "public_cidrs" {
  description = "Addresses allowed to reach the HTTPS (WAF) and RTMPS entries"
  type        = list(string)
  default     = ["0.0.0.0/0"]
}

variable "repository" {
  type    = string
  default = "https://github.com/SWARCH-1A/streaming.git"
}

variable "root_volume_gb" {
  type    = number
  default = 60
}

variable "session_hours" {
  description = "Each node stops itself after this many hours; start re-arms the timer"
  type        = number
  default     = 6
  validation {
    condition     = var.session_hours >= 1 && var.session_hours <= 6 && floor(var.session_hours) == var.session_hours
    error_message = "Use a whole session of 1 to 6 hours."
  }
}

variable "nodes_enabled" {
  description = "false removes the instances and keeps the Elastic IPs, key pair and security groups"
  type        = bool
  default     = true
}

variable "resource_prefix" {
  description = "Unique prefix; never reuse another installation's key pair or security groups"
  type        = string
  default     = "vault-tv-p4"
}

variable "source_sha" {
  description = "Immutable application commit being measured"
  type        = string
  validation {
    condition     = can(regex("^[0-9a-f]{40}$", var.source_sha))
    error_message = "source_sha must be an immutable, complete Git SHA."
  }
}

variable "max_nodes" {
  description = "Budget guard for this installation"
  type        = number
  default     = 8
}

variable "max_total_vcpus" {
  description = "Regional vCPU budget authorized for this installation"
  type        = number
  default     = 16
}

variable "generator_client_ips" {
  description = "Actual private source addresses for stress clients; A1/A2 always use one"
  type        = number
  default     = 1
  validation {
    condition     = var.generator_client_ips >= 1 && var.generator_client_ips <= 6 && floor(var.generator_client_ips) == var.generator_client_ips
    error_message = "Use one to six source addresses on the dedicated generator."
  }
}

variable "generator_ip_offset" {
  description = "Start of reserved secondary client addresses inside the selected default subnet; verify they are free"
  type        = number
  default     = 3000
}
