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

variable "project_name" {
  type        = string
  description = "Project name used as a base for resource naming"
  default     = "k8s-investigator"
}

variable "project_id" {
  type        = string
  description = "Google Cloud Project ID for resource deployment."
}

variable "region" {
  type        = string
  description = "Google Cloud region for resource deployment."
  default     = "us-east1"
}

variable "telemetry_logs_filter" {
  type        = string
  description = "Log Sink filter for capturing telemetry data. Captures logs with the `traceloop.association.properties.log_type` attribute set to `tracing`."
  default     = "labels.service_name=\"k8s-investigator\" labels.type=\"agent_telemetry\""
}

variable "gke_cluster_name" {
  type        = string
  description = "Private GKE Autopilot cluster name."
  default     = "k8s-agent-cluster"
}

variable "allowed_cidrs" {
  type        = string
  description = "Comma-separated CIDR allowlist or '*' for public access."
  default     = "*"
}

variable "internal_load_balancer" {
  type        = bool
  description = "Set true for a VPC-internal LoadBalancer (default false exposes a public External LoadBalancer IP)."
  default     = false
}

variable "load_balancer_source_ranges" {
  type        = list(string)
  description = "Optional L4 firewall CIDR allowlist for the LoadBalancer service (e.g. [\"YOUR_IP/32\"]). Empty keeps default access."
  default     = []
}

variable "mcp_server_source_ranges" {
  type        = list(string)
  description = "Optional L4 firewall CIDR allowlist for the in-cluster MCP server LoadBalancer. Empty allows Vertex AI Agent Runtime + bearer auth."
  default     = []
}

variable "agent_spiffe_ids" {
  type        = list(string)
  description = "Trusted agent SPIFFE IDs granted read-only GKE RBAC and impersonation via k8s-mcp-server. When empty, falls back to the shared MCP SA binding."
  default     = []
}

variable "mcp_oidc_audiences" {
  type        = list(string)
  description = "Expected OIDC audiences when k8s-mcp-server verifies agent SPIFFE identity JWTs."
  default     = []
}

variable "app_sa_roles" {
  description = "List of roles to assign to the application service account"
  type        = list(string)
  default = [

    "roles/aiplatform.user",
    "roles/logging.logWriter",
    "roles/cloudtrace.agent",
    "roles/storage.admin",
    "roles/serviceusage.serviceUsageConsumer",
  ]
}
