# Remote Kubernetes Cluster Troubleshooting via In-Cluster MCP Server

This runbook documents deploying an in-cluster **MCP (Model Context Protocol)** server inside GKE (`k8s-agent-cluster`), securing it with Google Secret Manager and read-only Kubernetes RBAC, and connecting **Vertex AI Agent Runtime** (`k8s-investigator`) as a remote MCP client without any local `kubeconfig`.

## 1. Architecture & Why MCP Solves Hosted Cluster Access

When `k8s-investigator` runs locally, it uses your `~/.kube/config` and local `kubectl` binary. Once deployed to **Vertex AI Agent Runtime**, the managed runtime container has no `kubectl` binary and no cluster credentials. Deploying a read-only MCP server inside `k8s-agent-cluster` lets the remote agent query live cluster resources cleanly over Streamable HTTP.

![Why do we need MCP architecture diagram](../docs/images/01-why-mcp.jpg)

![Implementation plan showing Agent Runtime to GKE MCP server](../docs/images/03-mcp-memory-bank-plan.jpg)

```mermaid
sequenceDiagram
    autonumber
    participant AR as Vertex AI Agent Runtime (k8s-investigator)
    participant SM as Google Secret Manager (k8s-mcp-auth-token)
    participant LB as GKE LoadBalancer (34.138.104.226:8080)
    participant MCP as k8s-mcp-server Pod (BearerAuthMiddleware + MCPServer)
    participant K8S as GKE API Server (k8s-mcp-readonly RBAC)

    SM-->>AR: Inject MCP_AUTH_TOKEN at container startup
    AR->>LB: POST /mcp (Authorization: Bearer <token>, Streamable HTTP)
    LB->>MCP: Forward TCP :8080
    MCP->>MCP: Validate bearer token via hmac.compare_digest
    MCP->>K8S: In-cluster ServiceAccount API call (get/list/watch only)
    K8S-->>MCP: Return pods, logs, events, or nodes JSON
    MCP-->>AR: Return MCP structuredContent + tool result
```

---

## 2. How Kubernetes Manifests & Secrets Are Managed (Terraform HCL)

All Kubernetes resources in this repository are declared in **Terraform HCL** via the HashiCorp `kubernetes` provider (`deployment/terraform/gke/providers.tf`) rather than separate YAML files:

- **[deployment/terraform/gke/mcp_server.tf](../deployment/terraform/gke/mcp_server.tf)**:
  - **`random_password.mcp_auth_token`** + **`google_secret_manager_secret.mcp_auth_token`**: Generates a 40-character bearer token in Secret Manager (`k8s-mcp-auth-token`) and grants `roles/secretmanager.secretAccessor` to the Agent Runtime service identity (`service-<project-number>@gcp-sa-aiplatform-re.iam.gserviceaccount.com`).
  - **`kubernetes_namespace_v1.mcp` (`k8s-mcp`)** & **`kubernetes_service_account_v1.mcp` (`k8s-mcp-server`)**: Isolated namespace and identity for the MCP server.
  - **`kubernetes_cluster_role_v1.mcp_readonly` (`k8s-mcp-readonly`)**: Strictly read-only (`get`, `list`, `watch`) on `pods`, `pods/log`, `pods/status`, `events`, `nodes`, `namespaces`, `services`, `endpoints`, `deployments`, `replicasets`, `statefulsets`, `daemonsets`, and `endpointslices`. Grants **zero** write/delete verbs and **zero** access to `secrets` or `configmaps`.
  - **`kubernetes_secret_v1.mcp_auth`**: Syncs `MCP_AUTH_TOKEN` into the GKE pod automatically.
  - **`kubernetes_deployment_v1.mcp`** & **`kubernetes_service_v1.mcp`**: Runs `k8s-mcp-server` on port `8080` behind a GCP Network LoadBalancer with `/healthz` probes.

*(The only YAML file in this repo is [examples/payments-db-deployment.yaml](../examples/payments-db-deployment.yaml) for local `kind` testing.)*

---

## 3. Five Read-Only Troubleshooting Tools Exposed Over MCP

Implemented in [k8s_mcp_server/k8s_client.py](../k8s_mcp_server/k8s_client.py) using the official `kubernetes` Python client (`config.load_incluster_config()`):

1. `get_cluster_pods(namespace="")`: Lists pods with phase, readiness, restart counts, and `waiting` / `terminated` reasons (including `OOMKilled` exit codes).
2. `get_pod_details(pod_name, namespace="default")`: Returns full container states, `last_state`, resource requests/limits, init containers, and pod conditions.
3. `fetch_pod_logs(pod_name, namespace="default", container="", previous=False, tail_lines=200)`: Reads live or `--previous` container logs with timestamps.
4. `get_k8s_events(namespace="", object_name="", event_type="", limit=50)`: Returns chronological Kubernetes events filtered by namespace, resource name, or `Warning` / `Normal`.
5. `get_nodes_info(node_name="")`: Inspects node `Ready` status, `MemoryPressure` / `DiskPressure` / `PIDPressure`, taints, unschedulable state, capacity, and allocatable resources.

---

## 4. Build, Terraform Apply & Deployment Steps

### 1. Build and Push `k8s-mcp-server` Image

```bash
gcloud builds submit k8s_mcp_server \
  --tag us-east1-docker.pkg.dev/k8s-investigation-agent-517622/k8s-investigator/k8s-mcp-server:latest \
  --project k8s-investigation-agent-517622
```

### 2. Provision GKE MCP Server & Secret Manager Resources

```bash
terraform -chdir=deployment/terraform/gke apply -auto-approve -input=false \
  -var=project_id=k8s-investigation-agent-517622 \
  -target=google_project_service.services \
  -target=random_password.mcp_auth_token \
  -target=google_secret_manager_secret.mcp_auth_token \
  -target=google_secret_manager_secret_version.mcp_auth_token \
  -target=google_secret_manager_secret_iam_member.re_mcp_token_accessor \
  -target=kubernetes_namespace_v1.mcp \
  -target=kubernetes_service_account_v1.mcp \
  -target=kubernetes_cluster_role_v1.mcp_readonly \
  -target=kubernetes_cluster_role_binding_v1.mcp_readonly \
  -target=kubernetes_secret_v1.mcp_auth \
  -target=kubernetes_service_v1.mcp \
  -target=kubernetes_deployment_v1.mcp

kubectl get svc,pods -n k8s-mcp
```

### 3. Deploy Agent Runtime Configured with `K8S_MCP_URL` & Secret Manager Token

```bash
export MCP_IP="$(kubectl get svc k8s-mcp-server -n k8s-mcp -o jsonpath='{.status.loadBalancer.ingress[0].ip}')"
unset GEMINI_API_KEY GOOGLE_API_KEY
agents-cli deploy -d agent_runtime \
  --project k8s-investigation-agent-517622 \
  --region us-east1 \
  --env-vars "K8S_MCP_URL=http://${MCP_IP}:8080/mcp" \
  --secrets "MCP_AUTH_TOKEN=k8s-mcp-auth-token:latest" \
  --no-confirm-project
```

---

## 5. Key Engineering Issues Caught & Fixed

1. **`mcp 2.x` (`MCPServer`) DNS-rebinding rejection (`421 Invalid Host`)**:
   `mcp==2.3.0` enables `TransportSecuritySettings(enable_dns_rebinding_protection=True)` by default when binding localhost, which rejects dynamic GCP LoadBalancer IP `Host` headers. Disabled DNS-rebinding rejection on [k8s_mcp_server/server.py](../k8s_mcp_server/server.py) alongside `stateless_http=True`, relying on `BearerAuthMiddleware` instead.
2. **ADK `McpToolset` skipping `header_provider` during `get_tools()`**:
   During initial discovery (`get_tools(readonly_context=None)`), ADK does not invoke `header_provider` when `readonly_context` is `None`. Passing `headers` directly inside `StreamableHTTPConnectionParams` in [src/k8s_investigator/adk_agent.py](../src/k8s_investigator/adk_agent.py) alongside `header_provider` guarantees `Authorization: Bearer ...` is always sent on both discovery and invocation.
3. **Vertex AI 8 MiB (`8,388,608` bytes) inline source limit**:
   Documentation screenshots inside `troubleshooting/images/` and `docs/images/` exceeded Vertex AI's inline source payload cap on `agents-cli deploy -d agent_runtime` (`400 INVALID_ARGUMENT`). Added [.gcloudignore](../.gcloudignore) excluding `docs/`, `troubleshooting/`, `examples/`, `tests/`, `deployment/`, `scripts/`, and `k8s_mcp_server/`.

---

## 6. Verification Results

- **Unauthenticated MCP request blocked**:
  `POST http://34.138.104.226:8080/mcp` without bearer token returned `HTTP 401`.
- **Health probe**:
  `GET http://34.138.104.226:8080/healthz` returned `{"status": "ok", "service": "k8s-mcp-server"}`.
- **Unit, Loopback MCP, and Integration Suite**:
  `uv run pytest tests/unit tests/integration -v` passed (**15 passed**).
- **Pre-deploy LLM-as-judge Eval**:
  `agents-cli eval run --config tests/eval/eval_config.yaml --region global --qps 2` passed (**3/3 cases scored 5.0/5 across all 3 metrics**).
- **Live Hosted Agent Runtime -> GKE MCP End-to-End Test (`:streamQuery`)**:

```bash
curl -sS -X POST \
  -H "Authorization: Bearer $(gcloud auth print-access-token)" \
  -H "Content-Type: application/json" \
  "https://us-east1-aiplatform.googleapis.com/v1/projects/791057061769/locations/us-east1/reasoningEngines/8474216490734714880:streamQuery" \
  -d '{"class_method":"async_stream_query","input":{"user_id":"mcp-verify","message":"Inspect our live cluster using your remote cluster tools: check node conditions and list pods in namespaces k8s-investigator and k8s-mcp."}}'
```

Observed tool calls executed by Agent Runtime over MCP:
- `get_nodes_info {}` -> returned both `ek-standard-8` GKE nodes (`Ready: True`, zero pressure conditions)
- `get_cluster_pods {'namespace': 'k8s-investigator'}` -> returned `k8s-investigator` replicas (`Running 1/1`)
- `get_cluster_pods {'namespace': 'k8s-mcp'}` -> returned `k8s-mcp-server-7f4bb48487-5th2w` (`Running 1/1`)

---

## 7. Console Verification Screenshots

In **Security > Secret Manager**, `k8s-mcp-auth-token` stores the generated bearer token (`Version 1`, `Enabled`, Google-managed encryption):

![Secret Manager k8s-mcp-auth-token Version 1 enabled](images/62-mcp-secret-manager-token.jpg)

In **Kubernetes Engine > Workloads**, both `k8s-investigator` (`2/2` pods in namespace `k8s-investigator`) and `k8s-mcp-server` (`1/1` pod in namespace `k8s-mcp`) run side-by-side on `k8s-agent-cluster`:

![GKE Workloads overview showing k8s-investigator and k8s-mcp-server healthy](images/63-mcp-gke-workloads-overview.jpg)

Opening `Deployment: k8s-mcp-server` confirms Revision 1 (`us-east1-docker.pkg.dev/k8s-investigation-agent-517622/k8s-investigator/k8s-mcp-server:latest`), running pod `k8s-mcp-server-7f4bb48487-5th2w`, Load balancer endpoint `34.138.104.226:8080`, and Secret `k8s-mcp-auth` mounted:

![Deployment details for k8s-mcp-server showing LoadBalancer endpoint and k8s-mcp-auth Secret](images/64-mcp-deployment-details.jpg)

Opening `Pod details` for `k8s-mcp-server-7f4bb48487-5th2w` verifies healthy resource limits (`0.5` CPU / `1Gi` memory request; `1` CPU / `2Gi` limit) and `Running` status:

![Pod details for k8s-mcp-server showing CPU, memory, and disk graphs](images/65-mcp-pod-details.jpg)

Visiting `http://34.138.104.226:8080` directly in a browser without the bearer token returns `HTTP 401` (`Unauthorized: invalid or missing bearer token.`), confirming unauthenticated callers cannot reach the Kubernetes API tools:

![Unauthenticated browser request returning 401 Unauthorized from BearerAuthMiddleware](images/66-mcp-unauth-bearer-401.png)

---

## 8. Running MCP Server Requests From Vertex AI Playground

You do not need to enter the MCP URL or bearer token in the Playground UI. Because Agent Runtime was deployed with `K8S_MCP_URL` and Secret Manager `MCP_AUTH_TOKEN`, `k8s-investigator` connects to the GKE MCP server automatically whenever you ask about the cluster:

1. Open your deployed Agent Engine in Google Cloud Console:
   `https://console.cloud.google.com/vertex-ai/agents/agent-engines/locations/us-east1/agent-engines/8474216490734714880?project=k8s-investigation-agent-517622`
2. Select the **Playground** tab.
3. Send a live cluster prompt, for example:
   - `"Inspect our live Kubernetes cluster: check node health and conditions, and list all pods in namespaces k8s-investigator and k8s-mcp."`
   - `"Check for any Warning events in the last hour across all namespaces and inspect k8s-mcp-server pod details and logs."`
   - `"Fetch the latest logs from pod k8s-mcp-server-7f4bb48487-5th2w in namespace k8s-mcp."`
4. Watch the Playground event/trace timeline execute `get_nodes_info`, `get_cluster_pods`, `get_pod_details`, `get_k8s_events`, and `fetch_pod_logs` remotely over MCP and return the investigation summary:

![Playground setup steps summarizing Secret Manager MCP token and live cluster prompts](images/67-mcp-playground-instructions.jpg)

![Vertex AI Playground executing remote get_nodes_info, get_cluster_pods, and get_k8s_events calls over MCP](images/68-mcp-playground-tool-calls.jpg)

![Playground displaying live GKE Autopilot Cluster Node Health and Conditions](images/69-mcp-playground-node-health.jpg)

![Gemini Platform Playground listing live k8s-mcp-server pod status and startup events](images/70-mcp-playground-mcp-pods.jpg)

Switching the Playground panel to **Traces** inspects OpenTelemetry spans across each remote MCP tool call (`MCP send tools/call get_nodes_info` at `48.51ms`, `MCP send tools/call get_cluster_pods` at `124.01ms` and `143.28ms` under Trace ID `958fc39f8f717baa741b216dea8a...`):

![Playground Traces view showing OpenTelemetry spans and latencies for remote MCP tools/call requests](images/71-mcp-playground-otel-traces.jpg)
