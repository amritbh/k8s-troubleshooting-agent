# Next Phase Plan: Agent Identity with SPIFFE (Chapter 7)

With **MCP** (`k8s-mcp-server`) and **Vertex AI Memory Bank** active in production, `k8s-investigator` can inspect our GKE cluster (`k8s-agent-cluster`) and recall prior incidents across sessions. The next production hardening milestone gives our agent its own verifiable **SPIFFE ID** via Gemini Enterprise Agent Platform (`--agent-identity`) and forwards that identity to GKE via Kubernetes user impersonation (`Impersonate-User`).

---

## 1. Why Agent Identity (SPIFFE) Matters: Before vs. After

![Why Agent Identity Before vs After SPIFFE diagram](images/04-why-agent-identity.jpg)

- **Before (Current State)**:
  - `k8s-investigator` runs under the shared Vertex AI Reasoning Engine service account (`service-791057061769@gcp-sa-aiplatform-re.iam.gserviceaccount.com`) and calls `k8s-mcp-server` using a shared bearer token (`k8s-mcp-auth-token`).
  - `k8s-mcp-server` executes every Kubernetes API request using its shared pod ServiceAccount (`system:serviceaccount:k8s-mcp:k8s-mcp-server`).
  - In Kubernetes audit logs, every read (or future write/remediation action if multiple agents share the MCP server) is attributed to `system:serviceaccount:k8s-mcp:k8s-mcp-server` instead of the specific calling agent.
- **After (Target SPIFFE Architecture)**:
  - Deploying with `--agent-identity` gives `k8s-investigator` a unique, platform-issued **SPIFFE ID**.
  - Each MCP request carries the agent's SPIFFE identity token.
  - `k8s-mcp-server` verifies the SPIFFE identity and sets Kubernetes `Impersonate-User` when calling the GKE API server, so GKE RBAC and **GKE Audit Logs** (`principalEmail`) attribute every action directly to the individual agent.

---

## 2. Current ("Before") Baseline Screenshots

### Agent Platform Identity Tab (Shared Service Account)
Before enabling `--agent-identity`, the Agent Platform **Identity** tab shows the default shared service account identity (`sa://service-791057061769@gcp-sa-aiplatform-re.iam.gserviceaccount.com`):

![Agent Platform Identity tab showing shared service account before enabling SPIFFE](../troubleshooting/images/84-agent-identity-before-shared-sa.png)

### Agent Platform Dashboard & Telemetry Baseline
Baseline Agent Runtime metrics (`26` sessions, `52` invocations, `426,821` input tokens, `62,056` output tokens):

![Agent Platform Dashboard baseline telemetry before SPIFFE rollout](../troubleshooting/images/85-agent-runtime-dashboard-baseline.png)

### Logs Explorer Audit Attribution Baseline
Querying Cloud Audit Logs by `protoPayload.authenticationInfo.principalEmail` before enabling SPIFFE shows API calls attributed to shared service accounts (`65` results including `GenerateMemories` and `GenerateAccessToken`):

![Logs Explorer filtered by principalEmail showing shared service account audit entries](../troubleshooting/images/86-logs-explorer-principal-email-audit.png)

Reference Cloud Logging queries covering GKE containers, Cloud Run, Agent Runtime, and identity audit trails (note that read-only Kubernetes `get`/`list`/`watch` calls also require enabling **Data Read** audit logs on the **Kubernetes Engine API**):

![Reference Logs Explorer queries for agent and MCP identities](../troubleshooting/images/87-logs-explorer-queries-reference.jpg)

---

## 3. The 6-Step SPIFFE Implementation Plan

![Agent Identity with SPIFFE 6-step implementation plan](images/05-spiffe-agent-identity-plan.jpg)

1. **Step 1 - Deploy with Platform Agent Identity (`--agent-identity`)**: Redeploy `k8s-investigator` to `agent_runtime` with Agent Identity enabled so Gemini Enterprise Agent Platform assigns a unique SPIFFE ID instead of the shared Reasoning Engine service account.
2. **Step 2 - Grant IAM Roles to the SPIFFE Identity**: Grant Vertex AI (`roles/aiplatform.user`), Cloud Logging (`roles/logging.logWriter`), telemetry, and Secret Manager permissions directly to the agent's new SPIFFE principal so Gemini calls, Memory Bank, and observability keep working.
3. **Step 3 - Attach SPIFFE Identity + Token on Outbound MCP Calls**: Update `create_k8s_mcp_toolset()` in [src/k8s_investigator/adk_agent.py](../src/k8s_investigator/adk_agent.py) to forward the agent's SPIFFE identity token headers alongside `MCP_AUTH_TOKEN` on every `/mcp` call.
4. **Step 4 - Verify SPIFFE Identity & Impersonate in `k8s-mcp-server`**: Update [k8s_mcp_server/server.py](../k8s_mcp_server/server.py) and [k8s_mcp_server/k8s_client.py](../k8s_mcp_server/k8s_client.py) to validate the incoming agent identity and pass `Impersonate-User` to the Kubernetes API server (`api_client` impersonation headers).
5. **Step 5 - Bind Read-Only GKE RBAC Directly to the Agent SPIFFE ID**: Update [deployment/terraform/gke/mcp_server.tf](../deployment/terraform/gke/mcp_server.tf) so direct cluster read permissions (`ClusterRole/k8s-mcp-readonly`) are bound to the agent's SPIFFE user identity instead of relying on broad shared `k8s-mcp-server` read permissions (`k8s-mcp-server` retains only impersonation rights for the verified agent identity).
6. **Step 6 - Verify Evals & Per-Agent Audit Logs ("After" State)**: Re-run `uv run pytest tests/unit tests/integration` and `agents-cli eval run`, enable Kubernetes Engine `DATA_READ` audit logs if needed, trigger live pod checks, and confirm GKE Audit Logs (`protoPayload.authenticationInfo.principalEmail`) record the agent's SPIFFE ID (capturing updated "After" Identity and Audit Log screenshots).
