output "ip" {
  description = "Address on the provider network (reachable with the UFCG VPN)."
  value       = openstack_compute_instance_v2.prom.access_ip_v4
}

output "flavor" {
  value = openstack_compute_instance_v2.prom.flavor_name
}

output "ssh" {
  value = "ssh ubuntu@${openstack_compute_instance_v2.prom.access_ip_v4}"
}
