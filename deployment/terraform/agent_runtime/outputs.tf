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

output "app_service_account_email" {
  description = "Application service account email"
  value       = google_service_account.app_sa.email
}

output "logs_bucket_name" {
  description = "Logs storage bucket name"
  value       = google_storage_bucket.logs_data_bucket.name
}

output "agent_gateway_id" {
  description = "Full resource name of the egress Agent Gateway"
  value       = google_network_services_agent_gateway.egress.id
}

output "agent_gateway_card" {
  description = "Output card (mTLS endpoint and root certificates) of the egress Agent Gateway"
  value       = google_network_services_agent_gateway.egress.agent_gateway_card
}

output "agent_gateway_allow_policy_id" {
  description = "Resource name of the least-privilege ALLOW AuthzPolicy attached to Agent Gateway"
  value       = try(google_network_security_authz_policy.allow_readonly[0].id, null)
}

output "agent_gateway_deny_policy_id" {
  description = "Resource name of the explicit DENY AuthzPolicy attached to Agent Gateway"
  value       = try(google_network_security_authz_policy.deny_mutations_and_secrets[0].id, null)
}
