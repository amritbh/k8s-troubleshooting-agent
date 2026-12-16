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

variable "app_sa_roles" {
  description = "List of roles to assign to the application service account"
  type        = list(string)
  default = [

    "roles/aiplatform.user",
    "roles/aiplatform.sessionUser",
    "roles/logging.logWriter",
    "roles/cloudtrace.agent",
    "roles/storage.admin",
    "roles/serviceusage.serviceUsageConsumer",
  ]
}

variable "agent_framework" {
  description = "Framework label on the Agent Runtime deployment. The Google Cloud console reads it to pick a playground; override it when the container is not an ADK app."
  type        = string
  default     = "google-adk"
}

variable "agent_gateway_name" {
  description = "Name of the egress Agent Gateway resource in var.region."
  type        = string
  default     = "k8s-investigator-gateway"
}

variable "agent_spiffe_id" {
  description = "SPIFFE ID of the Vertex AI Agent Runtime workload matched against CLIENT_CERT_URI_SAN by the Agent Gateway policies."
  type        = string
  default     = ""
}

variable "gateway_allowed_readonly_tools" {
  description = "Read-only MCP tool names approved for the agent's SPIFFE identity at Agent Gateway (max 10 MCP method params per AuthzPolicy)."
  type        = list(string)
  default = [
    "get_cluster_pods",
    "get_pod_details",
    "fetch_pod_logs",
    "get_k8s_events",
    "get_nodes_info",
    "list_pods",
    "get_pod_logs",
    "get_pod_events",
    "get_deployment_history",
    "investigate_kubernetes_logs",
  ]
}

variable "gateway_denied_tools" {
  description = "Mutating and secret-reading MCP tool names explicitly denied at Agent Gateway."
  type        = list(string)
  default = [
    "restart_deployment",
    "get_secret",
  ]
}
