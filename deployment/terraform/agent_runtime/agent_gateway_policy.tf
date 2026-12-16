# Copyright 2026 Amrit Bhattarai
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

# Least-privilege tool governance policies attached to the egress Agent Gateway.
# Evaluation order in Network Security AuthzPolicy:
#   1. Explicit DENY policies (blocks restart_deployment & get_secret)
#   2. Explicit ALLOW policies (permits approved read-only tools & *.googleapis.com)
#   3. Implicit deny-by-default for any non-matching tool.
#
# Note: Google-managed AGENT_TO_ANYWHERE Agent Gateways report
# clientCertChainVerified="false" (client_cert_validation_not_performed) in gateway_requests,
# so CLIENT_CERT_URI_SAN selectors do not match on the proxy tunnel. Scope policies
# directly to the Agent Gateway (where only our SPIFFE Reasoning Engine is bound),
# while k8s-mcp-server independently verifies the agent's RS256 SPIFFE OIDC JWT.

resource "google_network_security_authz_policy" "deny_mutations_and_secrets" {
  provider = google-beta
  count    = var.agent_spiffe_id != "" ? 1 : 0

  project        = var.project_id
  location       = var.region
  name           = "${var.project_name}-deny-mutations-secrets"
  description    = "Explicitly deny cluster mutations (restart_deployment) and secret reads (get_secret) on k8s-investigator-gateway."
  policy_profile = "REQUEST_AUTHZ"
  action         = "DENY"

  target {
    resources = [google_network_services_agent_gateway.egress.id]
  }

  http_rules {
    to {
      operations {
        mcp {
          base_protocol_methods_option = "SKIP_BASE_PROTOCOL_METHODS"
          methods {
            name = "tools/call"
            dynamic "params" {
              for_each = var.gateway_denied_tools
              content {
                exact = params.value
              }
            }
          }
        }
      }
    }
  }
}

resource "google_network_security_authz_policy" "allow_readonly" {
  provider = google-beta
  count    = var.agent_spiffe_id != "" ? 1 : 0

  project        = var.project_id
  location       = var.region
  name           = "${var.project_name}-allow-readonly-tools"
  description    = "Least-privilege ALLOW policy permitting only approved read-only MCP tools and Google Cloud APIs on k8s-investigator-gateway."
  policy_profile = "REQUEST_AUTHZ"
  action         = "ALLOW"

  target {
    resources = [google_network_services_agent_gateway.egress.id]
  }

  # Rule 1: Approved read-only MCP tool invocations + MCP protocol discovery
  http_rules {
    to {
      operations {
        mcp {
          base_protocol_methods_option = "MATCH_BASE_PROTOCOL_METHODS"
          methods {
            name = "tools/list"
          }
          methods {
            name = "tools/call"
            dynamic "params" {
              for_each = var.gateway_allowed_readonly_tools
              content {
                exact = params.value
              }
            }
          }
        }
      }
    }
  }

  # Rule 2: Allow outbound Google Cloud API calls (including ':443' Authority headers)
  http_rules {
    to {
      operations {
        hosts {
          contains = ".googleapis.com"
        }
      }
    }
  }
}
