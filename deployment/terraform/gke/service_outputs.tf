# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

output "gke_cluster_name" {
  description = "GKE cluster name"
  value       = google_container_cluster.app.name
}

output "gke_cluster_endpoint" {
  description = "GKE cluster endpoint"
  value       = google_container_cluster.app.endpoint
}

output "mcp_auth_secret_name" {
  description = "Secret Manager secret holding the MCP server bearer token"
  value       = google_secret_manager_secret.mcp_auth_token.secret_id
}

output "mcp_server_url" {
  description = "Streamable HTTP MCP server endpoint exposed over the GKE LoadBalancer"
  value       = try("http://${kubernetes_service_v1.mcp.status[0].load_balancer[0].ingress[0].ip}:8080/mcp", "")
}
