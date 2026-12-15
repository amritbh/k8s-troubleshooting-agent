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

variable "allowed_cidrs" {
  type        = string
  description = "Comma-separated CIDR allowlist or '*' for public access."
  default     = "*"
}

variable "vpc_name" {
  type        = string
  description = "Custom VPC network name for Cloud Run Direct VPC egress."
  default     = "k8s-agent-prod-vpc"
}

variable "egress_subnet_name" {
  type        = string
  description = "Private egress subnet name inside the VPC."
  default     = "k8s-agent-egress-subnet"
}

variable "egress_subnet_cidr" {
  type        = string
  description = "CIDR block for the private egress subnet."
  default     = "10.10.0.0/24"
}

variable "cloud_router_name" {
  type        = string
  description = "Cloud Router name for Cloud NAT."
  default     = "k8s-agent-router"
}

variable "cloud_nat_name" {
  type        = string
  description = "Cloud NAT gateway name."
  default     = "k8s-agent-nat"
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
