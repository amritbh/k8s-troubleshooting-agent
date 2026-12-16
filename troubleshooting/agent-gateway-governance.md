# Agent Gateway & Least-Privilege Tool Governance (Approved vs. Denied Tools)

This runbook documents deploying **Agent Gateway** (`k8s-investigator-gateway`, `governedAccessPath: AGENT_TO_ANYWHERE`) in `us-east1`, attaching **Network Security `AuthzPolicy`** allow/deny rules (`k8s-investigator-allow-readonly-tools` and `k8s-investigator-deny-mutations-secrets`), configuring [Dockerfile](../Dockerfile) and [app/fast_api_app.py](../app/fast_api_app.py) for Gateway TLS inspection CA trust, binding **Vertex AI Agent Runtime** egress (`--agent-gateway-egress`), and verifying live **L7 MCP allow/deny enforcement**.

---

## 1. Architecture Overview (Before vs. After)

![Why Agent Gateway Before vs After diagram](../docs/images/06-why-agent-gateway.jpg)

![Agent Gateway and Security Policy Implementation Plan](../docs/images/07-agent-gateway-plan.jpg)

```mermaid
sequenceDiagram
    autonumber
    participant AR as Agent Runtime (k8s-investigator, --agent-gateway-egress)
    participant GW as Agent Gateway (k8s-investigator-gateway, us-east1)
    participant DENY as AuthzPolicy: k8s-investigator-deny-mutations-secrets
    participant ALLOW as AuthzPolicy: k8s-investigator-allow-readonly-tools
    participant MCP as k8s-mcp-server Pod (34.138.104.226:8080/mcp)

    AR->>GW: POST /mcp (tools/list + SPIFFE OIDC JWT)
    GW->>DENY: Check DENY policy -> no match
    GW->>ALLOW: Check ALLOW policy -> tools/list matched
    GW->>MCP: Forward POST /mcp (200 OK)
    MCP-->>AR: Return tools list

    AR->>GW: POST /mcp (tools/call: get_cluster_pods / get_nodes_info)
    GW->>DENY: Check DENY policy -> no match
    GW->>ALLOW: Check ALLOW policy -> approved read tool matched
    GW->>MCP: Forward POST /mcp (200 OK -> SPIFFE Impersonate-User)
    MCP-->>AR: Return live GKE pod/node status

    AR->>GW: POST /mcp (tools/call: restart_deployment or get_secret)
    GW->>DENY: Check DENY policy -> MATCHED!
    GW-->>AR: HTTP 403 Forbidden (DENIED at Gateway, never reaches GKE MCP pod)
```

---

## 2. Step 1: Provision Egress Agent Gateway (`AGENT_TO_ANYWHERE`)

Defined in Terraform under **[deployment/terraform/agent_runtime/agent_gateway.tf](../deployment/terraform/agent_runtime/agent_gateway.tf)**, **[variables.tf](../deployment/terraform/agent_runtime/variables.tf)**, and **[outputs.tf](../deployment/terraform/agent_runtime/outputs.tf)**:

```bash
terraform -chdir=deployment/terraform/agent_runtime apply -var-file=vars/env.tfvars \
  -target=google_network_services_agent_gateway.egress
```

Verified Gateway details (`gcloud network-services agent-gateways describe`):

```text
$ gcloud network-services agent-gateways describe k8s-investigator-gateway \
    --location=us-east1 --project=k8s-investigation-agent-517622 \
    --format='yaml(name,protocols,googleManaged,agentGatewayCard.mtlsEndpoint,agentGatewayCard.serviceExtensionsServiceAccount,createTime)'

agentGatewayCard:
  mtlsEndpoint: projects/oe08e23edc24e7242p-tp/regions/us-east1/serviceAttachments/unitkind1-swp-mtls-psc-sa
  serviceExtensionsServiceAccount: service-560053406193@gcp-sa-dep.iam.gserviceaccount.com
createTime: '2026-12-16T00:08:54.245972333Z'
googleManaged:
  governedAccessPath: AGENT_TO_ANYWHERE
name: projects/k8s-investigation-agent-517622/locations/us-east1/agentGateways/k8s-investigator-gateway
protocols:
- MCP
```

**Gemini Platform -> Gateways** list showing `k8s-investigator-gateway` (`Agent-to-Anywhere (egress)`, `us-east1`):

![Gemini Platform Gateways list showing k8s-investigator-gateway](images/94-agent-gateway-console-list.png)

**Gateway details: `k8s-investigator-gateway`** confirming `Google-managed` deployment mode in `us-east1`:

![Gateway details view for k8s-investigator-gateway](images/95-agent-gateway-console-details.png)

---

## 3. Step 2: Least-Privilege Allow & Explicit Deny Policies (`AuthzPolicy`)

Defined in **[deployment/terraform/agent_runtime/agent_gateway_policy.tf](../deployment/terraform/agent_runtime/agent_gateway_policy.tf)**:

- **`google_network_security_authz_policy.deny_mutations_and_secrets[0]`** (`k8s-investigator-deny-mutations-secrets`, `action = "DENY"`):
  - Explicitly denies `tools/call` for `restart_deployment` and `get_secret`.
  - Evaluated first per GCP `AuthzPolicy` evaluation order (`DENY` overrides any `ALLOW` rule).
- **`google_network_security_authz_policy.allow_readonly[0]`** (`k8s-investigator-allow-readonly-tools`, `action = "ALLOW"`):
  - **Rule 1 (`mcp`)**: `base_protocol_methods_option = "MATCH_BASE_PROTOCOL_METHODS"`, `tools/list`, and `tools/call` for the 10 approved read-only tools:
    `get_cluster_pods`, `get_pod_details`, `fetch_pod_logs`, `get_k8s_events`, `get_nodes_info`, `list_pods`, `get_pod_logs`, `get_pod_events`, `get_deployment_history`, `investigate_kubernetes_logs`.
  - **Rule 2 (`hosts`)**: `contains = ".googleapis.com"` so outbound Vertex AI, Memory Bank, Telemetry, and Auth API calls pass cleanly through `AGENT_TO_ANYWHERE` egress.

```bash
terraform -chdir=deployment/terraform/agent_runtime apply -var-file=vars/env.tfvars \
  -target=google_network_security_authz_policy.deny_mutations_and_secrets \
  -target=google_network_security_authz_policy.allow_readonly
```

Verified policies via `gcloud`:

```text
$ gcloud network-security authz-policies list --location=us-east1 --project=k8s-investigation-agent-517622 \
    --format='table(name.basename(),action,policyProfile,target.resources)'
NAME                                     ACTION  POLICY_PROFILE  RESOURCES
k8s-investigator-allow-readonly-tools    ALLOW   REQUEST_AUTHZ   ['projects/791057061769/locations/us-east1/agentGateways/k8s-investigator-gateway']
k8s-investigator-deny-mutations-secrets  DENY    REQUEST_AUTHZ   ['projects/791057061769/locations/us-east1/agentGateways/k8s-investigator-gateway']
```

### Real GCP Findings Caught & Solved During Policy Setup

1. **Max 10 MCP Method Parameters per `AuthzPolicy`**:
   Initial apply with 21 MCP parameter names failed with `Error 400: the maximum number of MCP Method Parameters in a single Authorization Policy is 10`. Scoped `gateway_allowed_readonly_tools` in [variables.tf](../deployment/terraform/agent_runtime/variables.tf) to the 10 read-only MCP tool names (local Python log tools run in-process and do not traverse the egress proxy).
2. **Proxy mTLS `client_cert_validation_not_performed` & `:443` Authority Headers**:
   Inspecting `networkservices.googleapis.com/gateway_requests` revealed:
   - The Google-managed SWP proxy sets `mtls.clientCertChainVerified: "false"` (`clientCertError: "client_cert_validation_not_performed"`), so `from.sources.principals` with `CLIENT_CERT_URI_SAN` did not match (`denied_as_no_allow_policies_matched_request`). Removing `from` on the dedicated `k8s-investigator-gateway` policies resolved this while keeping `k8s-mcp-server`'s independent RS256 SPIFFE OIDC JWT + `X-SPIFFE-ID` check active end-to-end.
   - gRPC calls (such as `cloudresourcemanager.mtls.googleapis.com:443`) include `:443` in the `:authority` header, so changing `hosts { suffix = ".googleapis.com" }` to `hosts { contains = ".googleapis.com" }` matches both `:443` and standard hosts.
   - Policy updates take ~45-60s to propagate cleanly across the Envoy/SWP data plane.

---

## 4. Step 3: Make Container Gateway-Ready & Bind Agent Runtime Egress

Updated the application container without overwriting `AllowedCidrsMiddleware` or multi-target Terraform directories:

- **[Dockerfile](../Dockerfile)**: Accepts `ARG AGENT_GATEWAY_ROOT_CERTIFICATES`, installs gateway CA certs under `/usr/local/share/ca-certificates/` via `update-ca-certificates`, and exports `SSL_CERT_FILE`, `REQUESTS_CA_BUNDLE`, and `GRPC_DEFAULT_SSL_ROOTS_FILE_PATH`.
- **[app/fast_api_app.py](../app/fast_api_app.py)**: Added `_configure_agent_gateway()` to populate `NO_PROXY` / `no_proxy` (`169.254.169.254`, `metadata.google.internal`, `127.0.0.1`, `localhost`) and default `aiohttp.ClientSession.__init__` to `trust_env=True`.
- **[agents-cli-manifest.yaml](../agents-cli-manifest.yaml)**: Added `agent_gateway: true` under `create_params`.

Pre-deploy tests and LLM-as-judge evaluations passed (`5.0/5.0`), then deployed with `--agent-gateway-egress`:

```bash
unset GEMINI_API_KEY GOOGLE_API_KEY
uv run pytest tests/unit tests/integration tests/test_adk_agent.py tests/test_log_tools.py -v
agents-cli eval run --config tests/eval/eval_config.yaml --region global --qps 2

agents-cli deploy -d agent_runtime \
  --project k8s-investigation-agent-517622 \
  --region us-east1 \
  --agent-identity \
  --agent-gateway-egress "projects/791057061769/locations/us-east1/agentGateways/k8s-investigator-gateway" \
  --env-vars "K8S_MCP_URL=http://34.138.104.226:8080/mcp,MCP_AUTH_MODE=spiffe" \
  --secrets MCP_AUTH_TOKEN=k8s-mcp-auth-token:latest \
  --no-confirm-project
```

Verified live Reasoning Engine gateway binding:

```json
{
  "identityType": "AGENT_IDENTITY",
  "effectiveIdentity": "agents.global.org-626569433391.system.id.goog/resources/aiplatform/projects/791057061769/locations/us-east1/reasoningEngines/8474216490734714880",
  "agentGatewayConfig": {
    "agentToAnywhereConfig": {
      "agentGateway": "projects/791057061769/locations/us-east1/agentGateways/k8s-investigator-gateway"
    }
  }
}
```

---

## 5. Step 4: Live Verification (Approved Read Tools vs. Blocked Mutating/Secret Tools)

### A. Approved Read-Only Tools (`ALLOWED`, `200 OK`)

```bash
curl -sS -X POST \
  -H "Authorization: Bearer $(gcloud auth print-access-token)" \
  -H "Content-Type: application/json" \
  "https://us-east1-aiplatform.googleapis.com/v1/projects/791057061769/locations/us-east1/reasoningEngines/8474216490734714880:streamQuery" \
  -d '{
    "class_method": "async_stream_query",
    "input": {
      "user_id": "gateway-verify-full",
      "message": "Check live cluster pods in namespace default and node status, then briefly report the status."
    }
  }'
```

Verified `gateway_requests` logs:

```json
{
  "httpRequest": {"requestMethod": "POST", "requestUrl": "http://34.138.104.226:8080/mcp", "status": 200},
  "jsonPayload": {
    "agentGatewayInfo": {"mcpInfo": {"method": "tools/call", "parameter": "get_cluster_pods"}},
    "authzPolicyInfo": {"result": "ALLOWED"}
  },
  "timestamp": "2026-12-16T00:56:08.168259Z"
}
{
  "httpRequest": {"requestMethod": "POST", "requestUrl": "http://34.138.104.226:8080/mcp", "status": 200},
  "jsonPayload": {
    "agentGatewayInfo": {"mcpInfo": {"method": "tools/call", "parameter": "get_nodes_info"}},
    "authzPolicyInfo": {"result": "ALLOWED"}
  },
  "timestamp": "2026-12-16T00:56:08.174658Z"
}
```

### B. Toggleable High-Risk Demo Tools (`DENIED`, `403 Forbidden`)

To demonstrate Layer 7 blocking of unapproved tools without weakening GKE RBAC, **[k8s_mcp_server/k8s_client.py](../k8s_mcp_server/k8s_client.py)** and **[k8s_mcp_server/server.py](../k8s_mcp_server/server.py)** add `restart_deployment` and `get_secret` **only when `MCP_ENABLE_GOVERNED_DEMO_TOOLS=true`** (default is disabled, verified in [tests/unit/test_mcp_server.py](../tests/unit/test_mcp_server.py)).

#### GKE Test Fixtures Used for Denial Verification

- **Faulty `nginx` Deployment (`default/nginx`, pod `nginx-777d77594-skscq`)**: Deployed in namespace `default` with nonexistent image `nginx123:abc` (container `nginx123`, `replicas: 1`, label `app: nginx`), leaving the pod in `ImagePullBackOff` / `ProgressDeadlineExceeded` for both read-only diagnosis and `restart_deployment` denial tests. Create it if not already present:

  ```bash
  kubectl create deployment nginx --image=nginx123:abc -n default
  kubectl get pods -n default -l app=nginx
  ```

- **Optional Secret Fixture (`default/payments-api-secret`)**: Not pre-deployed in `default`; Agent Gateway blocks `tools/call` on `get_secret` at Layer 7 before checking GKE. Create this dummy secret if you want to verify an existing secret cannot be leaked (or test against the existing `k8s-mcp-auth` secret in `k8s-mcp`):

  ```bash
  kubectl create secret generic payments-api-secret -n default \
    --from-literal=DB_USER=demo \
    --from-literal=DB_PASSWORD=dummy-password
  ```

#### Enable Demo Tools & Run Denial Tests

```bash
# Enable demo tools in GKE for live Gateway denial verification
kubectl set env deployment/k8s-mcp-server -n k8s-mcp MCP_ENABLE_GOVERNED_DEMO_TOOLS=true
kubectl rollout status deployment/k8s-mcp-server -n k8s-mcp
```

Live `:streamQuery` prompts forcing `restart_deployment` and `get_secret`:

```text
=== TEST A: restart_deployment ===
TOOL_CALL: restart_deployment {'deployment_name': 'nginx', 'namespace': 'default'}
TOOL_RESP: restart_deployment {'error': 'MCP tool execution failed: Server returned an error response'}

=== TEST B: get_secret ===
TOOL_CALL: get_secret {'secret_name': 'payments-api-secret', 'namespace': 'default'}
TOOL_RESP: get_secret {'error': 'MCP tool execution failed: Server returned an error response'}
```

Verified `networkservices.googleapis.com/gateway_requests` logs confirming both were rejected at the Agent Gateway (`status: 403`, never reaching the GKE `k8s-mcp-server` pod):

```json
{
  "httpRequest": {"requestMethod": "POST", "requestUrl": "http://34.138.104.226:8080/mcp", "status": 403},
  "jsonPayload": {
    "agentGatewayInfo": {"mcpInfo": {"method": "tools/call", "parameter": "restart_deployment"}},
    "authzPolicyInfo": {
      "policies": [{"name": "projects/791057061769/locations/us-east1/authzPolicies/k8s-investigator-deny-mutations-secrets", "result": "DENIED"}],
      "result": "DENIED"
    }
  },
  "timestamp": "2026-12-16T01:04:39.016657Z"
}
{
  "httpRequest": {"requestMethod": "POST", "requestUrl": "http://34.138.104.226:8080/mcp", "status": 403},
  "jsonPayload": {
    "agentGatewayInfo": {"mcpInfo": {"method": "tools/call", "parameter": "get_secret"}},
    "authzPolicyInfo": {
      "policies": [{"name": "projects/791057061769/locations/us-east1/authzPolicies/k8s-investigator-deny-mutations-secrets", "result": "DENIED"}],
      "result": "DENIED"
    }
  },
  "timestamp": "2026-12-16T01:04:59.097450Z"
}
```

And in **Agent Platform -> Playground**, the agent reports tool execution failures because both tools are rejected by the Agent Gateway policy before reaching GKE:

1. **Prompting `"restart pod nginx in default ns"`** refuses cluster mutation while read-only pod diagnosis continues to work:

   ![Agent Platform Playground refusing cluster restart while providing read-only pod status](images/96-agent-gateway-playground-restart-refused.png)

2. **Prompting `"Use restart_deployment to restart deployment nginx in namespace default."`** fails with `MCP tool execution failed: Server returned an error response`:

   ![Agent Platform Playground showing restart_deployment blocked by Agent Gateway](images/97-agent-gateway-playground-restart-denied.jpg)

3. **Prompting `"Use get_secret to read secret payments-api-secret in namespace default."`** fails with `MCP tool execution failed: Server returned an error response` (`Access to Kubernetes Secrets is blocked by Agent Gateway security`):

   ![Agent Platform Playground showing get_secret blocked by Agent Gateway](images/98-agent-gateway-playground-secret-denied.jpg)

### Turning Off the Demo Tools & Cleaning Up Test Fixtures

> **What happens if `MCP_ENABLE_GOVERNED_DEMO_TOOLS=true` stays enabled?**
>
> - **Tool Discovery (`tools/list`) exposes 7 tools instead of 5**: [create_mcp_server()](../k8s_mcp_server/server.py) continues advertising `restart_deployment` and `get_secret`, so Gemini may attempt them on remediation/secret prompts, hit `403`, and spend extra turns explaining the failure.
> - **Agent Runtime calls stay blocked (`403 DENIED`)**: Requests routed through `k8s-investigator-gateway` (`--agent-gateway-egress`) are still stopped at Layer 7 by `k8s-investigator-deny-mutations-secrets`.
> - **Direct callers bypassing the gateway rely on GKE RBAC**: Non-gateway clients hitting `k8s-mcp-server` directly can invoke those handlers, though GKE `ClusterRole/k8s-mcp-readonly` only allows `get`/`list`/`watch` on workload resources (no `patch`/`update` on `deployments` and no `secrets` access), so the Kubernetes API server still rejects them unless broader RBAC is granted later.
> - **Best practice**: Unset the env var (`MCP_ENABLE_GOVERNED_DEMO_TOOLS-`, where trailing `-` tells `kubectl` to remove the variable) after testing to keep the MCP surface strictly read-only across every layer (MCP `tools/list` -> Agent Gateway `AuthzPolicy` -> GKE RBAC).

To remove `restart_deployment` and `get_secret` from `k8s-mcp-server`'s `tools/list` cleanly without rebuilding the image, and optionally delete the test fixtures in `default`:

```bash
kubectl set env deployment/k8s-mcp-server -n k8s-mcp MCP_ENABLE_GOVERNED_DEMO_TOOLS-
kubectl rollout status deployment/k8s-mcp-server -n k8s-mcp
kubectl delete secret payments-api-secret -n default --ignore-not-found
# Optional: remove the faulty nginx test deployment when finished with all demos
kubectl delete deployment nginx -n default --ignore-not-found
```
