variable "name" {
  description = "Name of the VM and of the resources created with it."
  type        = string
  default     = "prometheus-dev-alp"
}

variable "flavor_name" {
  description = "Flavor name. When empty, the flavor is the one with exactly var.vcpus and var.ram_mb."
  type        = string
  default     = ""
}

variable "vcpus" {
  type    = number
  default = 2
}

variable "ram_mb" {
  type    = number
  default = 4096
}

variable "image_name" {
  type    = string
  default = "ubuntu-24.04"
}

variable "network_name" {
  description = "Provider network, reachable from the LSD network and the UFCG VPN."
  type        = string
  default     = "provider"
}

variable "key_pair" {
  description = "Existing key pair in the suporte project (julio-mac holds ~/.ssh/id_ed25519)."
  type        = string
  default     = "julio-mac"
}

variable "security_groups" {
  description = "Existing groups in the suporte project: ssh opens port 22 and ICMP; default holds the egress rules."
  type        = list(string)
  default     = ["default", "ssh"]
}
