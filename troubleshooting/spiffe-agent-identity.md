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

When migrating an existing Reasoning Engine that already references Secret Manager secrets (`MCP_AUTH_TOKEN=k8s-mcp-auth-token:latest`), the very first `--agent-identity` deployment fails at container startup (`code: 3`) because Vertex AI has not yet created the agent's SPIFFE principal, so that principal cannot yet hold `roles/secretmanager.secretAccessor`.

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

**Assigned Agent Identity Details**:

- **Identity Type**: `AGENT_IDENTITY` (`serviceAccount: null`)
- **SPIFFE ID URI**: `spiffe://agents.global.org-626569433391.system.id.goog/resources/aiplatform/projects/791057061769/locations/us-east1/reasoningEngines/8474216490734714880`
- **IAM Principal Member**: `principal://agents.global.org-626569433391.system.id.goog/resources/aiplatform/projects/791057061769/locations/us-east1/reasoningEngines/8474216490734714880`

Initial `--agent-identity` transition diagnosing Secret Manager `code: 3` and retrying with `--remove-secrets MCP_AUTH_TOKEN`:

![Step 1 initial --agent-identity deploy retrying with --remove-secrets](images/88-spiffe-step1-secret-permission-retry.png)

Granting `roles/secretmanager.secretAccessor` to the provisioned SPIFFE principal and re-attaching `MCP_AUTH_TOKEN`:

![Step 1 granting Secret Manager access to SPIFFE principal and re-attaching secret](images/90-spiffe-step1-secret-iam-reattach.jpg)

Final Step 1 deployment output confirming the new `AGENT_IDENTITY` principal:

![Step 1 deployment success showing assigned SPIFFE Agent Identity](images/91-spiffe-step1-deploy-success.jpg)

Inspecting the deployed Reasoning Engine `spec.identityType`, `spec.effectiveIdentity`, and project IAM bindings:

![Step 1 Reasoning Engine spec inspection and initial IAM roles](images/92-spiffe-step1-spec-and-iam-roles.png)

Complete Step 1 identity & IAM summary for `reasoningEngines/8474216490734714880`:

![Step 1 complete assigned SPIFFE ID summary](images/93-spiffe-step1-identity-summary.jpg)

#### Google Cloud Console Verification ("After")

The Gemini Platform **Identity** tab now shows `Agent identity` (`principal://agents.global...`) instead of the legacy shared service account:

![Agent Platform Identity tab after enabling SPIFFE showing Agent identity principal](images/89-spiffe-agent-identity-console-tab.png)

Notice how the reasoning engine ID (`8474216490734714880`) in the **Identity** principal URI matches the **Resource** URI and URL path:

![Agent Platform Identity tab highlighting matching reasoning engine ID 8474216490734714880](images/95-spiffe-identity-resource-id-match.png)

Clicking into **IAM & Admin -> Managed Workload Identities -> System-generated identity** confirms `Workload Type: Agent Engine` and `Identity Type: System-generated agent identity`:

![Managed workload identity details page showing SPIFFE ID for Agent Engine](images/94-spiffe-managed-workload-identity-details.png)

---

### Step 2: Grant Google Cloud IAM Roles to the SPIFFE Principal & Remove Old SA Secret Binding

With `AGENT_IDENTITY` active, grant project-level Vertex AI, session, logging, monitoring, tracing, and quota roles directly to the SPIFFE principal, and revoke the legacy Reasoning Engine service account's access to `k8s-mcp-auth-token`:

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

# Revoke old Reasoning Engine shared SA from MCP secret
gcloud secrets remove-iam-policy-binding k8s-mcp-auth-token \
  --project="$PROJECT_ID" \
  --member="serviceAccount:service-791057061769@gcp-sa-aiplatform-re.iam.gserviceaccount.com" \
  --role="roles/secretmanager.secretAccessor"
```

Live verification confirmed Gemini inference plus live MCP calls (`get_cluster_pods`, `get_pod_details`, `fetch_pod_logs`) succeed under the SPIFFE principal:

![Step 2 project IAM role grants, old SA removal, and live Gemini plus MCP verification](images/96-spiffe-step2-iam-and-live-verify.png)

---

### Step 3: Attach SPIFFE Identity + OIDC Token on Every Outbound MCP Request

Implemented SPIFFE identity & OIDC token resolution in the agent client:

- **[src/k8s_investigator/agent_identity.py](../src/k8s_investigator/agent_identity.py)**:
  - `get_spiffe_id()`: Extracts the `spiffe://...` SAN URI from workload certificates (supporting `AGENT_SPIFFE_ID` override and returning `None` cleanly locally).
  - `get_mcp_identity_token(audience)`: Fetches and caches per-audience Google OIDC ID tokens via `google.oauth2.id_token.fetch_id_token_credentials`, refreshing automatically on expiry and returning `None` when no metadata server is present.
  - `build_mcp_auth_headers(mcp_url)`: Emits `X-SPIFFE-ID` and `X-Agent-Identity-Token` on every request, sending `Authorization: Bearer <oidc_token>` when `MCP_AUTH_MODE=spiffe` or when `MCP_AUTH_TOKEN` is absent.
- **[src/k8s_investigator/adk_agent.py](../src/k8s_investigator/adk_agent.py)**:
  - Updated `_mcp_headers` and `create_k8s_mcp_toolset` so dynamic `header_provider` refreshes SPIFFE auth headers on every outbound MCP request.
- **[tests/unit/test_agent_identity.py](../tests/unit/test_agent_identity.py)**:
  - Added unit tests covering X.509 SAN extraction, OIDC token caching/expiry refresh, transition vs. strict SPIFFE headers, and `McpToolset` `header_provider` wiring.

![Step 3 agent identity client code and unit test verification](images/97-spiffe-step3-agent-identity-code.jpg)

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
# Build updated MCP server and roll out GKE + Agent Runtime changes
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

unset GEMINI_API_KEY GOOGLE_API_KEY
agents-cli deploy -d agent_runtime \
  --project k8s-investigation-agent-517622 \
  --region us-east1 \
  --agent-identity \
  --env-vars "K8S_MCP_URL=http://34.138.104.226:8080/mcp,MCP_AUTH_MODE=spiffe" \
  --secrets MCP_AUTH_TOKEN=k8s-mcp-auth-token:latest \
  --no-confirm-project
```

Pre-deploy evaluation (`5.0/5.0` across all 3 cases), `pytest`, and targeted Terraform RBAC plan:

![Pre-deploy pytest, agents-cli eval run 5.0 scores, and targeted Terraform RBAC plan](images/98-spiffe-step4-5-6-eval-and-tf-plan.jpg)

Live `kubectl auth can-i` checks, `401` enforcement against non-SPIFFE calls, and live Agent Runtime -> `k8s-mcp-server` `200 OK` calls:

![Live RBAC can-i verification, 401 rejection, and Agent Runtime SPIFFE MCP logs](images/99-spiffe-live-rbac-and-mcp-verify.png)

---

### Step 6: Verify Agent SPIFFE Attribution in GKE Audit Logs

#### Important GCP Logging Discovery

1. **Enable Data Access audit logs for GKE reads**: By default, GKE only logs mutations (`create`/`patch`/`delete`) in `cloudaudit.googleapis.com/activity`. Read-only MCP tool calls (`io.k8s.core.v1.pods.get`, `io.k8s.core.v1.pods.list`, `io.k8s.core.v1.pods.log.get`) emit to **`cloudaudit.googleapis.com/data_access`**, which requires enabling `ADMIN_READ` and `DATA_READ` audit log configs on `container.googleapis.com` in project IAM.
2. **Where GKE records impersonation**: In Kubernetes impersonation (`Impersonate-User`), GKE records the MCP pod ServiceAccount in `protoPayload.authenticationInfo.principalEmail` (`system:serviceaccount:k8s-mcp:k8s-mcp-server`) and attributes the impersonated agent SPIFFE ID in:
   - `protoPayload.authenticationInfo.authoritySelector`
   - `labels."authorization.k8s.io/reason"` (`RBAC: allowed by ClusterRoleBinding "k8s-mcp-readonly" of ClusterRole "k8s-mcp-readonly" to User "spiffe://..."`)
3. **Cloud Run `dev-ui` vs. Agent Runtime**: Because Cloud Run (`k8s-investigator-791057061769.us-east1.run.app/dev-ui/`) does not have `--agent-identity`, requests to `k8s-mcp-server` return `401 Unauthorized` while **Agent Runtime** (`Playground` / `:streamQuery`) authenticates cleanly with its SPIFFE OIDC JWT.

Running a live investigation of failing pod `nginx-777d77594-skscq` (`ImagePullBackOff`, `98%` confidence) from **Agent Platform -> Playground**:

![Agent Platform Playground investigating nginx-777d77594-skscq over SPIFFE-authenticated MCP](images/100-spiffe-playground-nginx-investigation.png)

GKE **Cluster Details -> Logs -> Cluster Logs** showing `cloudaudit.googleapis.com/data_access` (`io.k8s.core.v1.pods.get` on `default:nginx-777d77594-skscq`) authorized via `ClusterRoleBinding "k8s-mcp-readonly"` for `User "spiffe://agents.global.org-626569433391.system.id.goog/resources/aiplatform/projects/791057061769/locations/us-east1/reasoningEngines/8474216490734714880"`:

![GKE Cluster Logs showing data_access audit log attributed to Agent SPIFFE ID](images/101-spiffe-gke-audit-log-entry.jpg)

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
