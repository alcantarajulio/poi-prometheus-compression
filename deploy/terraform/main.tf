# One VM in the LSD "suporte" project for the ALP selector test. It collects a
# sample from the LSD Prometheus API (read only) and runs the development
# Prometheus instances. Nothing here touches the production Prometheus or its
# exporters.

data "openstack_compute_flavor_v2" "by_name" {
  count = var.flavor_name == "" ? 0 : 1
  name  = var.flavor_name
}

data "openstack_compute_flavor_v2" "by_size" {
  count = var.flavor_name == "" ? 1 : 0
  vcpus = var.vcpus
  ram   = var.ram_mb
}

data "openstack_images_image_v2" "ubuntu" {
  name        = var.image_name
  most_recent = true
}

resource "openstack_compute_instance_v2" "prom" {
  name            = var.name
  flavor_id       = var.flavor_name == "" ? data.openstack_compute_flavor_v2.by_size[0].id : data.openstack_compute_flavor_v2.by_name[0].id
  image_id        = data.openstack_images_image_v2.ubuntu.id
  key_pair        = var.key_pair
  security_groups = var.security_groups
  user_data       = file("${path.module}/cloud-init.yaml")

  network {
    name = var.network_name
  }

  metadata = {
    owner   = "julio.alcantara"
    purpose = "poi-alp-selector-dev"
  }
}
