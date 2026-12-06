terraform {
  required_version = ">= 1.5"
  required_providers {
    openstack = {
      source  = "terraform-provider-openstack/openstack"
      version = ">= 2.0"
    }
  }
}

# Credentials come from the OS_* variables of the project's openrc file:
#   source ~/Downloads/Provisionamento-openrc.sh
provider "openstack" {}
