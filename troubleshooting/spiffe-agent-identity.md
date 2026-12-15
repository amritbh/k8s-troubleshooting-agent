# Agent Identity with SPIFFE (`--agent-identity`) and GKE Impersonation

This runbook documents migrating `k8s-investigator` on **Vertex AI Agent Runtime** from the shared Reasoning Engine service account to a platform-issued **SPIFFE ID**, enforcing Google OIDC SPIFFE verification in `k8s-mcp-server`, forwarding identity via Kubernetes `Impersonate-User`, binding `ClusterRole/k8s-mcp-readonly` directly to the agent's SPIFFE identity, and verifying per-agent attribution in **GKE Audit Logs**.

---

## 1. Architecture Overview (Before vs. After)

![Why Agent Identity Before vs After SPIFFE diagram](../docs/images/04-why-agent-identity.jpg)

![Agent Identity with SPIFFE 6-step implementation plan](../docs/images/05-spiffe-agent-identity-plan.jpg)

```mermaid
sequenceDiagram
    autonumber
    participant AR as Agent Runtime (k8s-investigator)
    participant STS as Google Managed Workload Identity Pool (STS / JWKS)
    participant MCP as k8s-mcp-server Pod (BearerAuthMiddleware)
    participant K8S as GKE API Server (k8s-agent-cluster)
    participant LOG as Cloud Audit Logs (data_access)

    AR->>AR: Fetch OIDC ID token for http://34.138.104.226:8080/mcp + X-SPIFFE-ID
    AR->>MCP: POST /mcp (Authorization: Bearer <oidc_jwt>, X-SPIFFE-ID, X-Agent-Identity-Token)
    MCP->>STS: Fetch & cache RS256 JWKS (sts.googleapis.com)
    MCP->>MCP: Verify JWT signature, iss, aud, exp, sub == allowed SPIFFE ID
    MCP->>K8S: Kubernetes API call with Impersonate-User: spiffe://...
    K8S->>K8S: Authorize ClusterRoleBinding/k8s-mcp-impersonator (SA) -> ClusterRoleBinding/k8s-mcp-readonly (SPIFFE User)
    K8S-->>LOG: Write Data Access log (principalEmail=k8s-mcp-server SA, authoritySelector=spiffe://...)
    K8S-->>MCP: Return pods / pod logs / events / nodes JSON
    MCP-->>AR: Return MCP tool response
```

---

## 2. Baseline ("Before") vs. Assigned Agent Identity ("After")

Before enabling `--agent-identity`, the Agent Platform **Identity** tab shows the shared Vertex AI Reasoning Engine service account (`sa://service-791057061769@gcp-sa-aiplatform-re.iam.gserviceaccount.com`):

![Agent Platform Identity tab before enabling SPIFFE showing shared service account](images/84-agent-identity-before-shared-sa.png)

### Step 1: Provision Platform-Issued SPIFFE ID (`--agent-identity`)

When migrating an existing Reasoning Engine that already references Secret Manager secrets (`MCP_AUTH_TOKEN=k8s-mcp-auth-token:latest`), the initial `--agent-identity` deployment fails at container startup (`code: 3`) because Vertex AI has not yet provisioned the agent's SPIFFE principal, so that principal cannot yet hold `roles/secretmanager.secretAccessor`.

The two-pass bootstrap resolves this cleanly:

1. Deploy once with `--agent-identity --remove-secrets MCP_AUTH_TOKEN` so Vertex AI creates the SPIFFE principal and `agents-cli` grants baseline IAM roles.
2. Grant `roles/secretmanager.secretAccessor` on `k8s-mcp-auth-token` to the new SPIFFE principal (`principal://agents.global.org-626569433391.system.id.goog/resources/aiplatform/projects/791057061769/locations/us-east1/reasoningEngines/8474216490734714880`).
3. Redeploy with `--agent-identity --secrets MCP_AUTH_TOKEN=k8s-mcp-auth-token:latest`.

```bash
unset GEMINI_API_KEY GOOGLE_API_KEY

# Pass 1: provision AGENT_IDENTITY without Secret Manager reference
agents-cli deploy -d agent_runtime \
  --project k8s-investigation-agent-517622 \
  --region us-east1 \
  --agent-identity \
  --env-vars K8S_MCP_URL=http://34.138.104.226:8080/mcp \
  --remove-secrets MCP_AUTH_TOKEN \
  --no-confirm-project

# Pass 2: grant Secret Manager access to the SPIFFE principal and re-attach secret
gcloud secrets add-iam-policy-binding k8s-mcp-auth-token \
  --project=k8s-investigation-agent-517622 \
  --member="principal://agents.global.org-626569433391.system.id.goog/resources/aiplatform/projects/791057061769/locations/us-east1/reasoningEngines/8474216490734714880" \
  --role="roles/secretmanager.secretAccessor"

agents-cli deploy -d agent_runtime \
  --project k8s-investigation-agent-517622 \
  --region us-east1 \
  --agent-identity \
  --env-vars K8S_MCP_URL=http://34.138.104.226:8080/mcp \
  --secrets MCP_AUTH_TOKEN=k8s-mcp-auth-token:latest \
  --no-confirm-project
```

Verify the provisioned Reasoning Engine identity via Vertex AI REST API:

```bash
curl -sS -H "Authorization: Bearer $(gcloud auth print-access-token)" \
  "https://us-east1-aiplatform.googleapis.com/v1beta1/projects/791057061769/locations/us-east1/reasoningEngines/8474216490734714880" \
  | python3 -c 'import json,sys; d=json.load(sys.stdin); s=d.get("spec",{}); print(json.dumps({"identityType": s.get("identityType"), "effectiveIdentity": s.get("effectiveIdentity"), "serviceAccount": s.get("serviceAccount")}, indent=2))'
```

Verified output:

```json
{
  "identityType": "AGENT_IDENTITY",
  "effectiveIdentity": "agents.global.org-626569433391.system.id.goog/resources/aiplatform/projects/791057061769/locations/us-east1/reasoningEngines/8474216490734714880",
  "serviceAccount": null
}
```

**Assigned Agent Identity Details**:

- **Identity Type**: `AGENT_IDENTITY` (`serviceAccount: null`)
- **SPIFFE ID URI**: `spiffe://agents.global.org-626569433391.system.id.goog/resources/aiplatform/projects/791057061769/locations/us-east1/reasoningEngines/8474216490734714880`
- **IAM Principal Member**: `principal://agents.global.org-626569433391.system.id.goog/resources/aiplatform/projects/791057061769/locations/us-east1/reasoningEngines/8474216490734714880`

#### Google Cloud Console Verification ("After")

The Gemini Platform **Identity** tab now shows `Agent identity` (`principal://agents.global...`) instead of the legacy shared service account:

![Agent Platform Identity tab after enabling SPIFFE showing Agent identity principal](images/88-spiffe-agent-identity-console-tab.png)

Notice how the reasoning engine ID (`8474216490734714880`) in the **Identity** principal URI matches the **Resource** URI and URL path:

![Agent Platform Identity tab highlighting matching reasoning engine ID 8474216490734714880](images/89-spiffe-identity-resource-id-match.png)

Clicking **View details** opens **IAM & Admin -> Managed Workload Identities -> System-generated identity**, showing `Workload Type: Agent Engine` and `Identity Type: System-generated agent identity`:

![Managed workload identity details page showing SPIFFE ID for Agent Engine](images/90-spiffe-managed-workload-identity-details.png)

---

### Step 2: Grant Google Cloud IAM Roles to the SPIFFE Principal & Remove Old SA Secret Binding

Grant project-level Vertex AI, session, logging, monitoring, tracing, and quota roles directly to the SPIFFE principal, and revoke the legacy Reasoning Engine service account's access to `k8s-mcp-auth-token`:

```bash
export PROJECT_ID="k8s-investigation-agent-517622"
export SPIFFE_MEMBER="principal://agents.global.org-626569433391.system.id.goog/resources/aiplatform/projects/791057061769/locations/us-east1/reasoningEngines/8474216490734714880"

for ROLE in \
  roles/aiplatform.user \
  roles/aiplatform.sessionUser \
  roles/logging.logWriter \
  roles/monitoring.metricWriter \
  roles/cloudtrace.agent \
  roles/serviceusage.serviceUsageConsumer \
  roles/browser \
  roles/cloudapiregistry.viewer; do
  gcloud projects add-iam-policy-binding "$PROJECT_ID" \
    --member="$SPIFFE_MEMBER" \
    --role="$ROLE" \
    --quiet
done

# Revoke legacy Reasoning Engine shared SA from MCP secret
gcloud secrets remove-iam-policy-binding k8s-mcp-auth-token \
  --project="$PROJECT_ID" \
  --member="serviceAccount:service-791057061769@gcp-sa-aiplatform-re.iam.gserviceaccount.com" \
  --role="roles/secretmanager.secretAccessor"
```

Verify project IAM roles bound to the SPIFFE principal:

```bash
gcloud projects get-iam-policy k8s-investigation-agent-517622 \
  --flatten="bindings[].members" \
  --filter='bindings.members:"agents.global.org-626569433391.system.id.goog"' \
  --format="table(bindings.role)"
```

```text
ROLE
roles/aiplatform.agentDefaultAccess
roles/aiplatform.sessionUser
roles/aiplatform.user
roles/browser
roles/cloudapiregistry.viewer
roles/cloudtrace.agent
roles/logging.logWriter
roles/monitoring.metricWriter
roles/serviceusage.serviceUsageConsumer
```

---

### Step 3: Attach SPIFFE Identity + OIDC Token on Every Outbound MCP Request

Implemented SPIFFE identity and OIDC token resolution in the agent client:

- **[src/k8s_investigator/agent_identity.py](../src/k8s_investigator/agent_identity.py)**:
  - `get_spiffe_id()`: Extracts the `spiffe://...` SAN URI from workload certificates (supporting `AGENT_SPIFFE_ID` override and returning `None` cleanly locally).
  - `get_mcp_identity_token(audience)`: Fetches and caches per-audience Google OIDC ID tokens via `google.oauth2.id_token.fetch_id_token_credentials`, refreshing automatically on expiry and returning `None` when no metadata server is present.
  - `build_mcp_auth_headers(mcp_url)`: Emits `X-SPIFFE-ID` and `X-Agent-Identity-Token` on every request, sending `Authorization: Bearer <oidc_token>` when `MCP_AUTH_MODE=spiffe` or when `MCP_AUTH_TOKEN` is absent.
- **[src/k8s_investigator/adk_agent.py](../src/k8s_investigator/adk_agent.py)**:
  - Updated `_mcp_headers` and `create_k8s_mcp_toolset` so dynamic `header_provider` refreshes SPIFFE auth headers on every outbound MCP request.
- **[tests/unit/test_agent_identity.py](../tests/unit/test_agent_identity.py)**:
  - Added unit coverage for X.509 SAN extraction, OIDC token caching/expiry refresh, transition vs. strict SPIFFE headers, and `McpToolset` `header_provider` wiring.

---

### Step 4 & Step 5: MCP Server OIDC Verification, `Impersonate-User`, & Kubernetes RBAC

#### MCP Server Verification & Impersonation

- **[k8s_mcp_server/auth.py](../k8s_mcp_server/auth.py)**:
  - `verify_spiffe_oidc_token`: Validates RS256 Google STS OIDC JWTs (`https://sts.googleapis.com/v1/organizations/626569433391/locations/global/workloadIdentityPools/agents.global.org-626569433391.system.id.goog/.well-known/openid-configuration`), checks `iss`, `aud`, `exp`, and `sub` against `ALLOWED_AGENT_SPIFFE_IDS`, verifies `X-SPIFFE-ID` matches `sub`, and stores the verified identity per request in `SPIFFE_USER_CTX` (read via `get_current_impersonate_user()`).
- **[k8s_mcp_server/server.py](../k8s_mcp_server/server.py)**:
  - Updated `BearerAuthMiddleware` to enforce SPIFFE OIDC verification whenever `ALLOWED_AGENT_SPIFFE_IDS` is set (rejecting static bearer tokens or missing tokens with HTTP `401`).
- **[k8s_mcp_server/k8s_client.py](../k8s_mcp_server/k8s_client.py)**:
  - Updated `_load_k8s_client()` to attach `Impersonate-User` (`get_current_impersonate_user()`) on every request-scoped Kubernetes `ApiClient`.

#### Kubernetes RBAC Least-Privilege Swap (Terraform)

In **[deployment/terraform/gke/mcp_server.tf](../deployment/terraform/gke/mcp_server.tf)** and **[deployment/terraform/gke/variables.tf](../deployment/terraform/gke/variables.tf)**:

- Removed `ServiceAccount k8s-mcp/k8s-mcp-server` from `ClusterRoleBinding/k8s-mcp-readonly` whenever `agent_spiffe_ids` is configured.
- Bound `ClusterRole/k8s-mcp-readonly` directly to `User` = `spiffe://agents.global.org-626569433391.system.id.goog/resources/aiplatform/projects/791057061769/locations/us-east1/reasoningEngines/8474216490734714880`.
- Created `ClusterRole/k8s-mcp-impersonator` and `ClusterRoleBinding/k8s-mcp-impersonator` so `ServiceAccount k8s-mcp/k8s-mcp-server` can only `impersonate` `users` matching that exact agent SPIFFE ID.
- Injected `ALLOWED_AGENT_SPIFFE_IDS` and `MCP_OIDC_AUDIENCES=http://34.138.104.226:8080/mcp` into the `k8s-mcp-server` GKE Deployment.

```bash
# 1. Build updated MCP server and roll out Terraform RBAC + GKE Deployment
gcloud builds submit k8s_mcp_server \
  --tag us-east1-docker.pkg.dev/k8s-investigation-agent-517622/k8s-investigator/k8s-mcp-server:latest \
  --project k8s-investigation-agent-517622

terraform -chdir=deployment/terraform/gke apply -auto-approve \
  -target=kubernetes_cluster_role_v1.mcp_impersonator \
  -target=kubernetes_cluster_role_binding_v1.mcp_impersonator \
  -target=kubernetes_cluster_role_binding_v1.mcp_readonly \
  -target=kubernetes_deployment_v1.mcp

kubectl rollout restart deployment/k8s-mcp-server -n k8s-mcp
kubectl rollout status deployment/k8s-mcp-server -n k8s-mcp

# 2. Deploy Agent Runtime with strict SPIFFE MCP mode
unset GEMINI_API_KEY GOOGLE_API_KEY
agents-cli deploy -d agent_runtime \
  --project k8s-investigation-agent-517622 \
  --region us-east1 \
  --agent-identity \
  --env-vars "K8S_MCP_URL=http://34.138.104.226:8080/mcp,MCP_AUTH_MODE=spiffe" \
  --secrets MCP_AUTH_TOKEN=k8s-mcp-auth-token:latest \
  --no-confirm-project
```

#### CLI & Evaluation Verification Output

1. **Unit & integration test suite** (`uv run pytest`):

```text
$ unset GEMINI_API_KEY GOOGLE_API_KEY && uv run pytest tests/unit tests/integration tests/test_adk_agent.py tests/test_log_tools.py -v
================== 36 passed, 56 warnings in 73.02s (0:01:13) ==================
```

2. **LLM-as-judge evaluation (`agents-cli eval run --config tests/eval/eval_config.yaml --region global --qps 2`)**:

```text
$ unset GEMINI_API_KEY GOOGLE_API_KEY && agents-cli eval run --config tests/eval/eval_config.yaml --region global --qps 2

Evaluation Summary

k8s_root_cause_and_evidence:
  num_cases_total: 3
  num_cases_valid: 3
  num_cases_error: 0
  mean_score: 5.0000
  stdev_score: 0.0000
  pass_rate: 1.0000

k8s_format_and_no_hallucination:
  num_cases_total: 3
  num_cases_valid: 3
  num_cases_error: 0
  mean_score: 5.0000
  stdev_score: 0.0000
  pass_rate: 1.0000

k8s_tool_trajectory_and_grounding:
  num_cases_total: 3
  num_cases_valid: 3
  num_cases_error: 0
  mean_score: 5.0000
  stdev_score: 0.0000
  pass_rate: 1.0000

RESULT: PASS (k8s_root_cause_and_evidence 5.00 >= 3.50; k8s_format_and_no_hallucination 5.00 >= 3.50; k8s_tool_trajectory_and_grounding 5.00 >= 3.50)
```

3. **Live Kubernetes RBAC verification (`kubectl auth can-i`)**:

```bash
SPIFFE="spiffe://agents.global.org-626569433391.system.id.goog/resources/aiplatform/projects/791057061769/locations/us-east1/reasoningEngines/8474216490734714880"

kubectl auth can-i list pods --as=system:serviceaccount:k8s-mcp:k8s-mcp-server
# no
kubectl auth can-i list events --as=system:serviceaccount:k8s-mcp:k8s-mcp-server
# no
kubectl auth can-i impersonate users/system:admin --as=system:serviceaccount:k8s-mcp:k8s-mcp-server
# no
kubectl auth can-i impersonate "users/${SPIFFE}" --as=system:serviceaccount:k8s-mcp:k8s-mcp-server
# yes
kubectl auth can-i list pods --as="$SPIFFE"
# yes
kubectl auth can-i get pods/log --as="$SPIFFE"
# yes
kubectl auth can-i delete pods --as="$SPIFFE"
# no
```

4. **Strict SPIFFE enforcement on MCP endpoint (`POST /mcp` without SPIFFE JWT returns `401`)**:

```bash
$ curl -sS -w "\nHTTP_CODE:%{http_code}\n" -X POST http://34.138.104.226:8080/mcp \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
{"error": "Unauthorized: missing SPIFFE identity token."}
HTTP_CODE:401
```

---

### Step 6: Verify Agent SPIFFE Attribution in GKE Audit Logs

#### Important GCP Logging Discovery

1. **Enable Data Access audit logs for GKE reads**: By default, GKE only logs write/RBAC mutations (`create`/`patch`/`delete`) in `cloudaudit.googleapis.com/activity`. Filtering Cluster Logs for `SPIFFE` before enabling Data Access logs only returns control-plane activity entries:

![GKE Cluster Logs before enabling Data Access audit logs showing only control-plane write events](images/92-spiffe-gke-logs-before-data-access.png)

   Read-only MCP tool calls (`io.k8s.core.v1.pods.get`, `io.k8s.core.v1.pods.list`, `io.k8s.core.v1.pods.log.get`) emit to **`cloudaudit.googleapis.com/data_access`**, which requires enabling `ADMIN_READ` and `DATA_READ` audit log configs on `container.googleapis.com` in project IAM.

2. **Where GKE records impersonation**: In Kubernetes impersonation (`Impersonate-User`), GKE records the MCP pod ServiceAccount in `protoPayload.authenticationInfo.principalEmail` (`system:serviceaccount:k8s-mcp:k8s-mcp-server`) and attributes the impersonated agent SPIFFE ID in:
   - `protoPayload.authenticationInfo.authoritySelector`
   - `labels."authorization.k8s.io/reason"` (`RBAC: allowed by ClusterRoleBinding "k8s-mcp-readonly" of ClusterRole "k8s-mcp-readonly" to User "spiffe://..."`)
3. **Cloud Run `dev-ui` vs. Agent Runtime**: Because Cloud Run (`k8s-investigator-791057061769.us-east1.run.app/dev-ui/`) does not have `--agent-identity`, requests to `k8s-mcp-server` return `401 Unauthorized` while **Agent Runtime** (`Playground` / `:streamQuery`) authenticates cleanly with its SPIFFE OIDC JWT.

Running a live investigation of failing pod `nginx-777d77594-skscq` (`ImagePullBackOff`, `98%` confidence) from **Agent Platform -> Playground**:

![Agent Platform Playground investigating nginx-777d77594-skscq over SPIFFE-authenticated MCP](images/91-spiffe-playground-nginx-investigation.png)

After enabling `ADMIN_READ` + `DATA_READ` on `container.googleapis.com`, GKE **Cluster Details -> Logs -> Cluster Logs** records `cloudaudit.googleapis.com/data_access` (`io.k8s.core.v1.pods.get` on `default:nginx-777d77594-skscq`) authorized via `ClusterRoleBinding "k8s-mcp-readonly"` for `User "spiffe://agents.global.org-626569433391.system.id.goog/resources/aiplatform/projects/791057061769/locations/us-east1/reasoningEngines/8474216490734714880"`:

![GKE Cluster Logs showing data_access audit log attributed to Agent SPIFFE ID](images/93-spiffe-gke-audit-log-entry.png)

#### Trigger Live Cluster Investigation via REST (`:streamQuery`)

Execute a live cluster check against the deployed **Agent Runtime** instance (`reasoningEngines/8474216490734714880`):

```bash
curl -sS -X POST \
  -H "Authorization: Bearer $(gcloud auth print-access-token)" \
  -H "Content-Type: application/json" \
  "https://us-east1-aiplatform.googleapis.com/v1/projects/791057061769/locations/us-east1/reasoningEngines/8474216490734714880:streamQuery" \
  -d '{
    "class_method": "async_stream_query",
    "input": {
      "user_id": "spiffe-step6-verify",
      "message": "Run a live cluster check on namespace default for failing nginx pods (check pod details, events, and node status) and summarize the root cause."
    }
  }'
```

Verified CLI trajectory and report summary returned from `:streamQuery`:

```text
TOOL_CALL: load_memory {'query': 'nginx failure default namespace'}
TOOL_CALL: get_cluster_pods {'namespace': 'default'}
TOOL_CALL: get_k8s_events {'namespace': 'default'}
TOOL_CALL: get_nodes_info {}
TOOL_CALL: get_pod_details {'pod_name': 'nginx-777d77594-skscq', 'namespace': 'default'}
TOOL_CALL: fetch_pod_logs {'namespace': 'default', 'pod_name': 'nginx-777d77594-skscq'}
TOOL_CALL: load_logs_from_text {'source_name': 'k8s-events-default-nginx', ...}
TOOL_CALL: summarize_logs {}
TOOL_CALL: detect_k8s_patterns {}
TOOL_CALL: extract_timeline {}
TOOL_CALL: format_incident_report {'incident_title': 'Pod Image Pull Failure (ImagePullBackOff) in default/nginx-777d77594-skscq', 'status_code': 'IMAGE_PULL_BACKOFF', 'severity': 'HIGH', 'confidence_percent': 100, ...}
```

#### Before vs. After Audit Log Comparison (CLI Output)

Compare **Before** (shared Reasoning Engine service account and shared MCP ServiceAccount permissions) against **After** (agent SPIFFE ID in GKE Data Access logs and Vertex AI API logs):

| Audit Layer | Before | After |
| --- | --- | --- |
| **GKE Kubernetes Audit Logs (`k8s_cluster`)** | `data_access` reads were not attributed per agent; `k8s-mcp-server` held direct `k8s-mcp-readonly` cluster permissions with no `authoritySelector` | Every read (`pods.list`, `nodes.list`, `pods.get`, `pods.log.get`) records `authoritySelector: "spiffe://..."` and `authorization.k8s.io/reason: RBAC: allowed by ClusterRoleBinding "k8s-mcp-readonly" ... to User "spiffe://..."` |
| **Google Cloud API Audit Logs (`GenerateMemories`)** | `principalEmail: "service-791057061769@gcp-sa-aiplatform-re.iam.gserviceaccount.com"` | `principalSubject: "principal://agents.global.org-626569433391.system.id.goog/resources/aiplatform/projects/791057061769/locations/us-east1/reasoningEngines/8474216490734714880"` |

**1. Query GKE Kubernetes Audit Logs ("After" SPIFFE Impersonation)**:

```bash
gcloud logging read 'resource.type="k8s_cluster" AND resource.labels.cluster_name="k8s-agent-cluster" AND protoPayload.authenticationInfo.authoritySelector:"spiffe://agents.global"' \
  --project=k8s-investigation-agent-517622 \
  --limit=10 \
  --freshness=15m \
  --format='json(timestamp,logName,protoPayload.methodName,protoPayload.resourceName,protoPayload.authenticationInfo,labels."authorization.k8s.io/reason")'
```

Verified CLI output (triggered directly by the `:streamQuery` run above):

```json
[
  {
    "labels": {
      "authorization.k8s.io/reason": "RBAC: allowed by ClusterRoleBinding \"k8s-mcp-readonly\" of ClusterRole \"k8s-mcp-readonly\" to User \"spiffe://agents.global.org-626569433391.system.id.goog/resources/aiplatform/projects/791057061769/locations/us-east1/reasoningEngines/8474216490734714880\""
    },
    "logName": "projects/k8s-investigation-agent-517622/logs/cloudaudit.googleapis.com%2Fdata_access",
    "protoPayload": {
      "authenticationInfo": {
        "authoritySelector": "spiffe://agents.global.org-626569433391.system.id.goog/resources/aiplatform/projects/791057061769/locations/us-east1/reasoningEngines/8474216490734714880",
        "principalEmail": "system:serviceaccount:k8s-mcp:k8s-mcp-server"
      },
      "methodName": "io.k8s.core.v1.pods.log.get",
      "resourceName": "core/v1/namespaces/default/pods/nginx-777d77594-skscq/log"
    },
    "timestamp": "2026-12-15T22:46:25.290001Z"
  },
  {
    "labels": {
      "authorization.k8s.io/reason": "RBAC: allowed by ClusterRoleBinding \"k8s-mcp-readonly\" of ClusterRole \"k8s-mcp-readonly\" to User \"spiffe://agents.global.org-626569433391.system.id.goog/resources/aiplatform/projects/791057061769/locations/us-east1/reasoningEngines/8474216490734714880\""
    },
    "logName": "projects/k8s-investigation-agent-517622/logs/cloudaudit.googleapis.com%2Fdata_access",
    "protoPayload": {
      "authenticationInfo": {
        "authoritySelector": "spiffe://agents.global.org-626569433391.system.id.goog/resources/aiplatform/projects/791057061769/locations/us-east1/reasoningEngines/8474216490734714880",
        "principalEmail": "system:serviceaccount:k8s-mcp:k8s-mcp-server"
      },
      "methodName": "io.k8s.core.v1.pods.get",
      "resourceName": "core/v1/namespaces/default/pods/nginx-777d77594-skscq"
    },
    "timestamp": "2026-12-15T22:46:25.251857Z"
  },
  {
    "labels": {
      "authorization.k8s.io/reason": "RBAC: allowed by ClusterRoleBinding \"k8s-mcp-readonly\" of ClusterRole \"k8s-mcp-readonly\" to User \"spiffe://agents.global.org-626569433391.system.id.goog/resources/aiplatform/projects/791057061769/locations/us-east1/reasoningEngines/8474216490734714880\""
    },
    "logName": "projects/k8s-investigation-agent-517622/logs/cloudaudit.googleapis.com%2Fdata_access",
    "protoPayload": {
      "authenticationInfo": {
        "authoritySelector": "spiffe://agents.global.org-626569433391.system.id.goog/resources/aiplatform/projects/791057061769/locations/us-east1/reasoningEngines/8474216490734714880",
        "principalEmail": "system:serviceaccount:k8s-mcp:k8s-mcp-server"
      },
      "methodName": "io.k8s.core.v1.nodes.list",
      "resourceName": "core/v1/nodes"
    },
    "timestamp": "2026-12-15T22:46:22.734018Z"
  },
  {
    "labels": {
      "authorization.k8s.io/reason": "RBAC: allowed by ClusterRoleBinding \"k8s-mcp-readonly\" of ClusterRole \"k8s-mcp-readonly\" to User \"spiffe://agents.global.org-626569433391.system.id.goog/resources/aiplatform/projects/791057061769/locations/us-east1/reasoningEngines/8474216490734714880\""
    },
    "logName": "projects/k8s-investigation-agent-517622/logs/cloudaudit.googleapis.com%2Fdata_access",
    "protoPayload": {
      "authenticationInfo": {
        "authoritySelector": "spiffe://agents.global.org-626569433391.system.id.goog/resources/aiplatform/projects/791057061769/locations/us-east1/reasoningEngines/8474216490734714880",
        "principalEmail": "system:serviceaccount:k8s-mcp:k8s-mcp-server"
      },
      "methodName": "io.k8s.core.v1.pods.list",
      "resourceName": "core/v1/namespaces/default/pods"
    },
    "timestamp": "2026-12-15T22:46:22.732842Z"
  }
]
```

**2. Query Google Cloud API Audit Logs ("Before" Shared SA vs. "After" SPIFFE Principal)**:

```bash
# BEFORE: historical Reasoning Engine shared service account
gcloud logging read 'protoPayload.authenticationInfo.principalEmail="service-791057061769@gcp-sa-aiplatform-re.iam.gserviceaccount.com"' \
  --project=k8s-investigation-agent-517622 \
  --limit=1 \
  --freshness=7d \
  --format='json(timestamp,logName,protoPayload.methodName,protoPayload.resourceName,protoPayload.authenticationInfo)'

# AFTER: live Agent Runtime SPIFFE principal
gcloud logging read 'protoPayload.authenticationInfo.principalSubject:"agents.global.org-626569433391.system.id.goog"' \
  --project=k8s-investigation-agent-517622 \
  --limit=1 \
  --freshness=1h \
  --format='json(timestamp,logName,protoPayload.methodName,protoPayload.resourceName,protoPayload.authenticationInfo)'
```

Verified Before vs. After output:

```json
// BEFORE (2026-12-15T06:15:11Z)
{
  "logName": "projects/k8s-investigation-agent-517622/logs/cloudaudit.googleapis.com%2Factivity",
  "protoPayload": {
    "authenticationInfo": {
      "oauthInfo": {
        "oauthClientId": "105073202046608478731"
      },
      "principalEmail": "service-791057061769@gcp-sa-aiplatform-re.iam.gserviceaccount.com",
      "principalSubject": "serviceAccount:service-791057061769@gcp-sa-aiplatform-re.iam.gserviceaccount.com"
    },
    "methodName": "google.cloud.aiplatform.v1beta1.MemoryBankService.GenerateMemories",
    "resourceName": "projects/791057061769/locations/us-east1/reasoningEngines/8474216490734714880"
  },
  "timestamp": "2026-12-15T06:15:11.894885Z"
}

// AFTER (2026-12-15T22:47:00Z, during live SPIFFE investigation)
{
  "logName": "projects/k8s-investigation-agent-517622/logs/cloudaudit.googleapis.com%2Factivity",
  "protoPayload": {
    "authenticationInfo": {
      "oauthInfo": {
        "oauthClientId": "clientidmetadata.googleapis.com/agents.global.org-626569433391.system.id.goog/resources/aiplatform/projects/791057061769/locations/us-east1/reasoningEngines/8474216490734714880"
      },
      "principalSubject": "principal://agents.global.org-626569433391.system.id.goog/resources/aiplatform/projects/791057061769/locations/us-east1/reasoningEngines/8474216490734714880",
      "serviceAccountDelegationInfo": [{}]
    },
    "methodName": "google.cloud.aiplatform.v1beta1.MemoryBankService.GenerateMemories",
    "resourceName": "projects/791057061769/locations/us-east1/reasoningEngines/8474216490734714880"
  },
  "timestamp": "2026-12-15T22:47:00.357861Z"
}
```

#### Console & Logs Explorer Filter Queries

- **GKE -> Clusters -> `k8s-agent-cluster` -> Logs -> Cluster Logs** search bar (avoids unrelated `system:gke-spiffe-controller` control-plane watch logs):
  ```text
  8474216490734714880
  ```
- **Cloud Logging -> Logs Explorer** exact query:
  ```text
  resource.type="k8s_cluster"
  resource.labels.cluster_name="k8s-agent-cluster"
  protoPayload.authenticationInfo.authoritySelector="spiffe://agents.global.org-626569433391.system.id.goog/resources/aiplatform/projects/791057061769/locations/us-east1/reasoningEngines/8474216490734714880"
  ```

> **Log Volume Tip**: Leaving `ADMIN_READ` + `DATA_READ` active on `container.googleapis.com` also logs internal GKE control-plane watch traffic (`system:clouddns`, `system:gke-spiffe-controller`). Remove the `auditConfigs` block from project IAM after finishing verification if you want to minimize Cloud Logging ingestion volume.
