# Custom VPC network setup for Cloud Run direct VPC egress and Cloud NAT.

resource "google_compute_network" "prod_vpc" {
  name                    = var.vpc_name
  project                 = var.project_id
  auto_create_subnetworks = false
  depends_on              = [resource.google_project_service.services]
}

resource "google_compute_subnetwork" "egress_subnet" {
  name                     = var.egress_subnet_name
  project                  = var.project_id
  region                   = var.region
  network                  = google_compute_network.prod_vpc.id
  ip_cidr_range            = var.egress_subnet_cidr
  private_ip_google_access = true
}

resource "google_compute_router" "nat_router" {
  name    = var.cloud_router_name
  project = var.project_id
  region  = var.region
  network = google_compute_network.prod_vpc.id
}

resource "google_compute_router_nat" "cloud_nat" {
  name                               = var.cloud_nat_name
  project                            = var.project_id
  region                             = var.region
  router                             = google_compute_router.nat_router.name
  nat_ip_allocate_option             = "AUTO_ONLY"
  source_subnetwork_ip_ranges_to_nat = "LIST_OF_SUBNETWORKS"

  subnetwork {
    name                    = google_compute_subnetwork.egress_subnet.id
    source_ip_ranges_to_nat = ["ALL_IP_RANGES"]
  }
}
