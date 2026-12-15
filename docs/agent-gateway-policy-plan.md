# Next Phase Plan: Agent Gateway & Tool Governance Policies (Approved vs. Denied Tools)

With **MCP** (`k8s-mcp-server`), **Vertex AI Memory Bank**, and **SPIFFE Agent Identity** (`--agent-identity` -> Kubernetes `Impersonate-User`) live in production, we can reliably verify *who* the agent is in both GCP API logs and GKE audit logs. The next governance milestone (**Pillar 3: GOVERN**) adds **Agent Gateway** and a **Least-Privilege Security Policy** so platform/security teams strictly control *which tools* `k8s-investigator` can call, even if new mutating or secret-reading tools are later introduced in agent code.

---

## 1. Why Agent Gateway Matters: Before vs. After

![Why Agent Gateway Before vs After diagram](images/06-why-agent-gateway.jpg)

- **Problem (Identity Without Tool Governance)**:
  - A SPIFFE ID establishes cryptographic workload identity, but identity alone does not prevent a developer from adding or exposing high-risk tools (for example `restart_deployment` or `get_secret`) and redeploying the agent.
  - Without a gateway-level tool policy, outbound calls bypass runtime governance: mutating tools can restart workloads (`payments-api`) and secret-reading tools can leak database credentials or API keys (`payments-api-secret`).
- **Solution (Egress Agent Gateway + Semantic Governance Policy)**:
  - Binding Vertex AI Agent Runtime egress through an **Agent Gateway** (`governedAccessPath: AGENT_TO_ANYWHERE`) places a centralized policy enforcement point outside the agent's application code.
  - A **Least-Privilege Security Policy** matched to the agent's SPIFFE identity (`spiffe://agents.global.org-626569433391.system.id.goog/resources/aiplatform/projects/791057061769/locations/us-east1/reasoningEngines/8474216490734714880`) explicitly **APPROVES** read-only Kubernetes inspection and log-analysis tools while **DENYING** `restart_deployment` and `get_secret`.

---

## 2. Implementation Architecture & Flow

![Agent Gateway and Security Policy Implementation Plan](images/07-agent-gateway-plan.jpg)

```mermaid
flowchart LR
    subgraph Runtime["Vertex AI Agent Runtime (k8s-investigator)"]
        Agent["k8s-investigator\n(SPIFFE ID + --agent-gateway CA)"]
        ApprovedCall["Proposed Read Tool Call\n(get_cluster_pods, fetch_pod_logs, ...)"]
        DeniedCall["Proposed High-Risk Call\n(restart_deployment, get_secret)"]
        Agent --> ApprovedCall
        Agent --> DeniedCall
    end

    subgraph GW["Agent Gateway (k8s-investigator-gateway, us-east1)"]
        EgressGW["Egress Proxy\n(AGENT_TO_ANYWHERE, MCP)"]
        Policy{"Security / Semantic Governance Policy\n(Client Cert SAN = Agent SPIFFE ID)"}
        EgressGW --> Policy
    end

    subgraph Cluster["GKE: k8s-agent-cluster"]
        MCP["k8s-mcp-server Pod"]
        K8s["GKE API Server\n(k8s-mcp-readonly RBAC)"]
        MCP --> K8s
    end

    DeniedBox["X Blocked by Gateway Policy\n(500 / Tool Call Denied)"]

    ApprovedCall -->|"Outbound MCP over HTTPS/TLS"| EgressGW
    DeniedCall -->|"Outbound MCP over HTTPS/TLS"| EgressGW
    Policy -->|"ALLOW (read-only tools)"| MCP
    Policy -->|"DENY (restart_deployment, get_secret)"| DeniedBox
```

---

## 3. Step-by-Step Implementation Plan

### Step 0 (Optional Demo Risk Simulation): Demonstrate Ungoverned Mutating & Secret Tools

To observe the before-vs-after security boundary in a live test (without weakening production read-only RBAC permanently):

- Add test/demo tools (`restart_deployment`, `get_secret`) or expose equivalent MCP/HTTP tool endpoints in a test deployment (`payments-api` failing pod + `payments-api-secret` sample Secret in `default` namespace).
- Verify that before gateway governance is attached, asking the agent to troubleshoot/fix `payments-api` or inspect `payments-api-secret` triggers the mutating or secret-reading path directly.

*(Alternatively, skip exposing real secret/write access on `k8s-agent-cluster` and attach those declarations solely so the Gateway policy can demonstrate blocking them cleanly.)*

### Step 1: Make the Container Gateway-Ready & Provision the Egress Agent Gateway

1. **Scaffold Agent Gateway Root CA Trust**:
   Run `agents-cli scaffold enhance . --agent-gateway` so [Dockerfile](../Dockerfile) consumes `AGENT_GATEWAY_ROOT_CERTIFICATES` and [app/fast_api_app.py](../app/fast_api_app.py) trusts the egress proxy CA (`trust_env=True`, `NO_PROXY` for metadata/loopback).
2. **Create `k8s-investigator-gateway` (`us-east1`, `AGENT_TO_ANYWHERE`)**:
   Because `agents-cli deploy` binds an existing gateway rather than creating it, provision the egress `AgentGateway` (`protocols: [MCP]`, `governedAccessPath: AGENT_TO_ANYWHERE`) via Terraform (`google_network_services_agent_gateway` in `google-beta`) or Google Cloud Console (**Gemini Platform -> Gateways**):
   - Target resource: `projects/791057061769/locations/us-east1/agentGateways/k8s-investigator-gateway`

### Step 2: Create the Least-Privilege Tool Governance Policy (Tied to SPIFFE ID)

Create a **Semantic Governance Policy (SGP)** / Agent Gateway tool policy bound to the agent's SPIFFE URI SAN (`spiffe://agents.global.org-626569433391.system.id.goog/resources/aiplatform/projects/791057061769/locations/us-east1/reasoningEngines/8474216490734714880`):

- **Allowed Tools (Read-Only)**:
  - Remote GKE MCP tools: `get_cluster_pods`, `get_pod_details`, `fetch_pod_logs`, `get_k8s_events`, `get_nodes_info` (plus `get_deployment_history`, `get_service_endpoints`, `list_k8s_contexts` where exposed)
  - Log inspection & reporting tools: `load_logs_from_path`, `load_logs_from_text`, `summarize_logs`, `detect_k8s_patterns`, `search_logs`, `get_log_window`, `extract_timeline`, `format_incident_report`
- **Denied Tools (Write & Secret Exposure)**:
  - `restart_deployment`
  - `get_secret`

### Step 3: Attach Policy to `k8s-investigator-gateway` & Bind Agent Runtime Egress

1. Attach the least-privilege policy to `k8s-investigator-gateway`.
2. Deploy Agent Runtime bound to the egress gateway (keeping `--agent-identity`, `K8S_MCP_URL`, and `MCP_AUTH_MODE=spiffe`):
   ```bash
   unset GEMINI_API_KEY GOOGLE_API_KEY
   agents-cli deploy -d agent_runtime \
     --project k8s-investigation-agent-517622 \
     --region us-east1 \
     --agent-identity \
     --agent-gateway-egress "projects/791057061769/locations/us-east1/agentGateways/k8s-investigator-gateway" \
     --env-vars "K8S_MCP_URL=http://34.138.104.226:8080/mcp,MCP_AUTH_MODE=spiffe" \
     --secrets MCP_AUTH_TOKEN=k8s-mcp-auth-token:latest \
     --no-confirm-project
   ```

### Step 4: Verify Gateway Enforcement, Evaluations & Audit Logs

1. Re-run `uv run pytest tests/unit tests/integration tests/test_adk_agent.py tests/test_log_tools.py -v` and `agents-cli eval run --config tests/eval/eval_config.yaml --region global --qps 2`.
2. In **Agent Platform -> Playground** (fresh session):
   - Confirm read-only investigation prompts (`get_cluster_pods`, `fetch_pod_logs`, `get_k8s_events`, `get_nodes_info`) continue to pass through the Gateway to `k8s-mcp-server`.
   - Ask the agent to restart a deployment or read `payments-api-secret` and confirm the Agent Gateway blocks `restart_deployment` and `get_secret` (returning a policy denial without restarting any pod or exposing secret data).
3. Inspect Cloud Logging / Gateway telemetry (`iap.googleapis.com` / Gateway logs) to confirm allowed vs. denied verdicts under the agent's SPIFFE identity.
