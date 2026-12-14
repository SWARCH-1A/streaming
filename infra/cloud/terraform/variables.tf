variable "region" {
  type    = string
  default = "us-east-2"
}

variable "availability_zone" {
  type    = string
  default = "us-east-2a"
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
  default = 40
}

variable "nodes_enabled" {
  description = "false removes the instances and keeps the Elastic IPs, key pair and security groups"
  type        = bool
  default     = true
}
