# Prompts & Cookbook for `k8s-investigator`

This guide separates prompts into two tracks based on how you are interacting with the project:

- **[Part A: User & Operator Prompts](#part-a-user--operator-prompts-using-k8s-investigator)**: Prompts you send **to `k8s-investigator`** to analyze logs, troubleshoot live clusters (`kind` or GKE), or query deployed cloud endpoints.
- **[Part B: Builder & Developer Prompts](#part-b-builder--developer-prompts-building-or-extending-this-project)**: Prompts you send **to your coding agent** (wired with `agents-cli` skills) to build a similar agent from scratch, add tools, run evaluations, and deploy to Google Cloud.

## Before You Run Prompts

If you authenticate via Google Cloud Vertex AI (Application Default Credentials in `app/.env`), unset any `GEMINI_API_KEY` or `GOOGLE_API_KEY` in your shell so Vertex AI ADC takes precedence:

```bash
unset GEMINI_API_KEY GOOGLE_API_KEY
```

*(If you use an AI Studio API key instead without GCP billing setup, keep `export GEMINI_API_KEY="<your-key>"`.)*

---

## Part A: User & Operator Prompts (Using `k8s-investigator`)

Send these prompts directly to the running agent via `agents-cli run`, `k8s-investigate`, ADK Web UI (`/dev-ui/`), or remote API endpoints.

### A1. Local Log Files & Pasted-Log Prompts

#### Bundled Sample Logs (`agents-cli run`)

```bash
# OOMKilled + CrashLoopBackOff investigation
agents-cli run "Investigate examples/oom_crashloop.log and explain the root cause with line-numbered evidence"

# ImagePullBackOff causing downstream CoreDNS failure
agents-cli run "Investigate examples/imagepull_dns.log. What is the primary failure and how does it relate to the DNS error?"
```

#### Pasted Log Snippets

```bash
# Kernel OOMKilled investigation
agents-cli run "Investigate these pasted logs:
2026-12-14T10:00:01Z INFO pod/billing-api Memory limit 256Mi, current RSS 255Mi
2026-12-14T10:00:02Z ERROR kernel Out of memory: Killed process 88 (java)
2026-12-14T10:00:03Z WARN kubelet Pod billing-api State: Terminated Reason: OOMKilled ExitCode: 137"

# Multi-issue RBAC Forbidden + PersistentVolume FailedMount
agents-cli run "Investigate these Kubernetes logs:
2026-12-13T14:00:01Z INFO Starting controller
2026-12-13T14:00:03Z ERROR pods is forbidden: User \"system:serviceaccount:prod:audit-bot\" cannot list resource \"pods\" in API group \"\" at the cluster scope
2026-12-13T14:00:05Z ERROR FailedMount: Unable to attach or mount volumes for pod audit-bot-0: volume data-vol is already exclusively attached to node-2"
```

#### Standalone CLI (`k8s-investigate`) & Offline Mode

```bash
# Boxed terminal incident report (default) with step trace
uv run k8s-investigate examples/oom_crashloop.log --verbose

# Specific follow-up question rendered as Markdown or JSON
uv run k8s-investigate examples/oom_crashloop.log \
  --query "Why did orders-api fail readiness probes?" \
  --format markdown

# Deterministic offline analysis (no LLM or API credentials needed)
uv run k8s-investigate examples/oom_crashloop.log --offline --verbose

# Pipe live container logs directly from kubectl
kubectl logs deploy/orders-api --all-containers --timestamps | uv run k8s-investigate -
```

### A2. Live Kubernetes Cluster Prompts (`kind` or GKE)

Once your local `kind` cluster (`demo-cluster`) or cloud cluster context is reachable via `kubectl`, run:

#### Discover Contexts & Failing Pods

```bash
agents-cli run "Investigate failing pods in context kind-demo-cluster namespace default, including deployment history and events"
```

#### Single-Pod Failure (`ImagePullBackOff` or Silent `OOMKilled`)

```bash
# ImagePullBackOff demo (broken image deployment)
agents-cli run "Identify issue with the failing nginx pod in context kind-demo-cluster namespace default and check events and deployment history"

# Silent MySQL OOMKilled repro (examples/payments-db-deployment.yaml)
agents-cli run "Identify the issue with pod payments-db in context kind-demo-cluster namespace default"
```

#### Node Conditions, Taints & Resource Pressure (`get_nodes_info`)

```bash
agents-cli run "Check node health, pressure conditions, allocatable capacity, and cordoned/tainted status in context kind-demo-cluster"
```

#### Service Selector & Endpoint Health (`get_service_endpoints`)

```bash
agents-cli run "Check if services in namespace default on context kind-demo-cluster have healthy ready endpoints or selector mismatches"
```

### A3. Querying Live Deployed Cloud Endpoints

Once strict SPIFFE enforcement (`ALLOWED_AGENT_SPIFFE_IDS` + `MCP_AUTH_MODE=spiffe`) is active on `k8s-mcp-server`, **Vertex AI Agent Runtime** (`Playground`, `:streamQuery`, and `--mode agent_runtime`) holds the provisioned `--agent-identity` SPIFFE ID needed for live GKE MCP calls. **Cloud Run** (`/dev-ui/`, `--mode a2a`) does not carry `--agent-identity`, so it can still investigate pasted logs and query Memory Bank, while live GKE MCP calls return `401` unless an allowed identity or bearer mode is configured.

#### Interactive Web UI (Agent Platform Playground or ADK `/dev-ui/`)

Open **Vertex AI -> Agent Platform -> Deployments -> `k8s-investigator` -> Playground** (recommended when SPIFFE MCP is enabled), or `https://<CLOUD_RUN_URL>/dev-ui/` from an allowlisted IP, and send:
- `"Hey what can you do ?"`
- `"Investigate these pasted logs: 2026-12-14T10:00:01Z WARN kubelet Pod api-7f State: Terminated Reason: OOMKilled ExitCode: 137"`
- `"what is the issue with nginx pod in default ns"` (Agent Runtime Playground with live GKE SPIFFE MCP)

#### Remote CLI (`agents-cli run --url`)

```bash
# 1. Vertex AI Agent Runtime (IAM / ADC auth; full live GKE SPIFFE MCP + Memory Bank)
agents-cli run \
  --url "https://us-east1-aiplatform.googleapis.com/v1/projects/<project-number>/locations/us-east1/reasoningEngines/<engine-id>" \
  --mode agent_runtime \
  "Investigate these pasted logs: 2026-12-14T10:00:01Z ERROR kernel Out of memory: Killed process 88 (java)"

# 2. Cloud Run (A2A mode; pasted-log analysis and Memory Bank)
agents-cli run \
  --url "https://<CLOUD_RUN_URL>" \
  --mode a2a \
  "Investigate these pasted logs: 2026-12-14T10:00:01Z ERROR kernel Out of memory: Killed process 88 (java)"

# 3. GKE External LoadBalancer (A2A mode)
agents-cli run \
  --url "http://<GKE_EXTERNAL_IP>:8080" \
  --mode a2a \
  "Investigate these pasted logs: 2026-12-14T10:00:01Z ERROR kernel Out of memory: Killed process 88 (java)"
```

*(For Cloud Shell or REST automation against Agent Runtime `:streamQuery`, see [troubleshooting/agent-runtime-deployment.md](../troubleshooting/agent-runtime-deployment.md). For Internal LoadBalancer port-forwarding on GKE, see [troubleshooting/gke-deployment.md](../troubleshooting/gke-deployment.md).)*

### A4. Live GKE MCP, Memory Bank Recall & SPIFFE Audit Prompts

Use these prompts against the **Vertex AI Agent Runtime** deployment (`Playground` or `agents-cli run --mode agent_runtime`):

```text
# Live cluster inspection over SPIFFE-authenticated GKE MCP
"Check node health, pressure conditions, and verify the status of pods in namespace k8s-mcp and default."

# Cross-session Memory Bank recall before live verification
"We just got a new alert for nginx in default namespace. Check memory first for any past root cause and remediation, then confirm live cluster pod status."

# Focused ImagePullBackOff diagnosis on GKE
"what is the issue with nginx pod in default ns"
```

After running a live cluster prompt, confirm per-agent attribution in **GKE -> Clusters -> `k8s-agent-cluster` -> Logs -> Cluster Logs** by filtering for your Reasoning Engine ID (or in **Logs Explorer** with `protoPayload.authenticationInfo.authoritySelector="spiffe://..."`), as shown in [troubleshooting/spiffe-agent-identity.md](../troubleshooting/spiffe-agent-identity.md).

---

## Part B: Builder & Developer Prompts (Building or Extending This Project)

Send these prompts to your coding agent (configured with `agents-cli` skills such as `google-agents-cli-adk-code`, `google-agents-cli-eval`, and `google-agents-cli-deploy`) to rebuild this project from scratch or extend an existing copy.

### B1. Build From Scratch Step-by-Step (7 Stages)

#### Stage 1: Project Setup & Scaffolding (Pillar 1 - BUILD)

1. **Bootstrap the ADK Python agent project**:
   > `"Scaffold a new Python ADK agent project named k8s-investigator using agents-cli, wired with GEMINI.md rules, app/agent.py, and basic unit/eval directories."`
2. **Add indexed log ingestion & pattern detection tools**:
   > `"Build an indexed LogStore module and expose ADK tools (load_logs_from_path, load_logs_from_text, summarize_logs, detect_k8s_patterns, search_logs, get_log_window, extract_timeline) backed by tool_context.state so the agent never guesses line numbers."`
3. **Add read-only Kubernetes cluster tools**:
   > `"Add read-only kubectl wrapper tools (list_k8s_contexts, get_cluster_pods, get_pod_details, get_deployment_history, get_k8s_events, get_nodes_info, get_service_endpoints, fetch_pod_logs) so the agent can troubleshoot live clusters safely without any write/delete permissions."`
4. **Add structured boxed output & deterministic confidence scoring**:
   > `"Add a format_incident_report tool that renders a boxed terminal incident report (summary, root cause, diagnostic signature, line-numbered evidence, timeline, next steps) and computes a deterministic confidence score from after_tool_callback tool signals rather than letting the model guess a percentage."`
5. **Document setup & architecture**:
   > `"Add setup steps to README.md (including how to claim Google Cloud $300 free credits and configure Vertex AI ADC), and create docs/architecture.md with system and application flow diagrams."`

#### Stage 2: Local Cluster Testing (`kind`) & Hallucination Fixes

6. **Reproduce `ImagePullBackOff` on `kind`**:
   > `"Create a local kind cluster named demo-cluster, deploy a broken nginx image (nginxabc:123) that enters ImagePullBackOff, and verify the agent diagnoses it using cluster events, pod details, and deployment history."`
7. **Reproduce silent `OOMKilled` (`payments-db`)**:
   > `"Deploy a MySQL pod with an insufficient 128Mi memory limit so kubelet logs show no OOM string, verify our get_pod_details and get_nodes_info tools catch Exit Code 137 / OOMKilled instead of hallucinating, and document the workflow."`

#### Stage 3: LLM-as-Judge Evaluation Workflow

8. **Synthesize scenarios and configure grading criteria**:
   > `"Synthesize Kubernetes incident evaluation test cases covering OOMKilled, CrashLoopBackOff, ImagePullBackOff, node MemoryPressure, readiness probe failure, and service endpoint issues. Configure tests/eval/eval_config.yaml with custom LLM-as-judge rubrics for root cause evidence, boxed format compliance, and tool trajectory."`
9. **Generate traces, grade, and iterate**:
   > `"Run agents-cli eval run on our dataset, inspect the trace scorecard, fix any failing cases or missing tools, and re-run until every metric scores 4.5+ out of 5."`

#### Stage 4: Multi-Target Production Deployments (Pillar 2 - DEPLOY & SCALE)

10. **Deploy to Vertex AI Agent Runtime**:
    > `"Set agent_runtime as the deployment target, pass pre-deploy evals, enable required APIs (including cloudresourcemanager.googleapis.com for telemetry), deploy to Vertex AI Agent Engine, and verify with CLI, REST :streamQuery, and Cloud Console Playground."`
11. **Deploy to Cloud Run (preserving `agent_runtime`)**:
    > `"Preserve the agent_runtime Terraform config in its own directory, switch deployment target to cloud_run with a custom VPC, Private Google Access egress subnet, Cloud Router/NAT, and AllowedCidrsMiddleware in app/fast_api_app.py, then deploy publicly with ALLOWED_CIDRS='*' for verification."`
12. **Deploy to GKE Autopilot (preserving all 3 targets)**:
    > `"Preserve agent_runtime and cloud_run configs side-by-side alongside gke in deployment/terraform/, configure a private GKE Autopilot cluster with Workload Identity, HPA, PDB, and External LoadBalancer, and add target comparison + teardown steps to README.md."`

#### Stage 5: Network Hardening & IP Allowlisting (Pillar 3 - GOVERN)

13. **Restrict public endpoints to your own IP**:
    > `"Add load_balancer_source_ranges and automatic external_traffic_policy = 'Local' to the GKE Service Terraform, ignore *.auto.tfvars in .gitignore, apply your IPv4/IPv6 allowlist across both GKE LoadBalancer and Cloud Run without committing personal IPs to git, and document the architecture and runbooks."`

#### Stage 6: Remote GKE MCP Access & Memory Bank (Pillar 2 - SCALE)

14. **Deploy an in-cluster MCP server on GKE and connect Agent Runtime**:
    > `"Switch the agent's deployment target to agent_runtime, set up a read-only k8s-mcp-server inside k8s-agent-cluster via Terraform HCL + Secret Manager, configure the agent to discover and invoke those 5 tools remotely without a local kubeconfig, and verify live calls."`
15. **Enable cross-session Memory Bank recall**:
    > `"Set up Vertex AI Memory Bank (--memory-bank) on Agent Runtime so k8s-investigator automatically saves root-cause findings after each Kubernetes investigation and recalls past incidents across sessions, verified with unit tests and live Playground recall."`

#### Stage 7: Agent Identity with SPIFFE & GKE Impersonation (Pillar 3 - GOVERN)

16. **Provision platform SPIFFE ID & least-privilege GCP IAM roles**:
    > `"Give our agent its own SPIFFE agent identity (--agent-identity) on Agent Platform instead of the shared service account, grant its new SPIFFE principal the required Vertex AI, logging, monitoring, tracing, and Secret Manager roles, and revoke old shared SA access."`
17. **Attach SPIFFE OIDC tokens on outbound MCP requests**:
    > `"Update the agent code (agent_identity.py and adk_agent.py) so McpToolset refreshes and sends X-SPIFFE-ID and Google OIDC identity tokens on every MCP request."`
18. **Verify SPIFFE JWTs in MCP, impersonate in GKE RBAC, & verify audit logs**:
    > `"Update k8s-mcp-server to verify Google STS OIDC JWTs and forward Impersonate-User to the GKE API server, remove direct cluster read access from the shared MCP ServiceAccount, bind ClusterRole/k8s-mcp-readonly directly to the agent SPIFFE ID, enable GKE Data Read audit logging on container.googleapis.com, and confirm authoritySelector attribution in GKE Audit Logs."`

#### Stage 8: Agent Gateway & Tool Governance Policies

19. **Create the Agent Gateway (`AGENT_TO_ANYWHERE`)**:
    > `"Create an Agent Gateway named k8s-investigator-gateway in us-east1 with governed access path AGENT_TO_ANYWHERE using Terraform."`
20. **Create least-privilege allow/deny AuthzPolicies**:
    > `"Create a least-privilege policy for our agent's SPIFFE identity that only allows read-only MCP tools and explicitly denies mutations (restart_deployment) and secrets (get_secret), then verify live policy behavior."`
21. **Bind Agent Runtime egress to the gateway & verify enforcement**:
    > `"Attach the least-privilege policy to k8s-investigator-gateway, bind Agent Runtime egress to the gateway (with Gateway root CA trust in Dockerfile and HTTP proxy env preservation in fast_api_app.py), add opt-in demo tools (restart_deployment, get_secret) gated by MCP_ENABLE_GOVERNED_DEMO_TOOLS, and verify approved reads pass (200 ALLOWED) while restart_deployment and get_secret are blocked (403 DENIED) in gateway_requests logs."`

#### Stage 9: Observability, Budget Alerts & Agent Governance

22. **Enable telemetry & prompt/response capture without changing logic**:
    > `"Enable telemetry on our agent runtime deployment and redeploy it. Do not change the agent's investigation logic or install new tracing libraries."`
23. **Configure optional GCS prompt storage**:
    > `"Configure the optional GCS prompt bucket named prompts_store_agent for storing GenAI prompt and completion JSONL records."`
24. **Set up OpenTelemetry metrics & Cloud Monitoring budget alerts**:
    > `"Record tokens per investigation, tool calls per investigation, and duration per investigation at the end of every run using OpenTelemetry, and set up the Cloud Monitoring alert for investigations exceeding token or duration budgets."`
25. **Create the formal governance specification**:
    > `"Create the governance document in docs/governance/agent-governance.md answering: who owns the agent, its gateway permissions, what it can and cannot remember in Memory Bank, who reviews changes, eval pass criteria, and who can access telemetry data."`

### B2. Task-Specific Coding-Agent Prompts (Extending Existing Code)

Use these standalone prompts anytime you want your coding agent to modify a single tool, run evaluations, or extend security and deployment targets:

#### Adding Individual Tools

- `"Add a tool called get_deployment_history so the agent can analyze recent image, resource, or env changes in a pod's Deployment."`
- `"Add a tool called get_nodes_info to inspect node conditions, pressure states, allocatable capacity, taints, and live resource usage."`
- `"Add a tool called get_service_endpoints so the agent can detect services with no endpoints or NotReady pods."`

#### Evaluation Synthesis, Trace Generation & Grading

- `"Synthesize 10 Kubernetes incident test cases for our evaluation dataset related to OOMKilled, CPU throttling, container crash, CrashLoopBackOff, node MemoryPressure, node NotReady, readiness probe failure, incorrect resource requests/limits, service has no endpoints, and service routes to unhealthy pods."`
- `"Execute the agent on our test dataset tests/eval/datasets/basic-dataset.json and generate traces."`
- `"Grade the recorded traces against tests/eval/eval_config.yaml and show me the test scorecard."`

#### Target-Specific Deployment & Security

- `"Set the deployment target to agent_runtime, run pre-deploy evaluation, and deploy to our GCP project."`
- `"Keep agent_runtime config preserved, configure cloud_run with custom VPC egress and Cloud NAT, and deploy publicly with ALLOWED_CIDRS='*'."`
- `"Configure gke deployment on cluster k8s-agent-cluster while keeping all three deploy targets, expose via External LoadBalancer, and deploy."`
- `"Restrict our live GKE LoadBalancer and Cloud Run public endpoints so only my current IP is whitelisted without committing personal IPs to git."`

#### MCP, Memory Bank, SPIFFE Identity & Agent Gateway

- `"Set up an MCP server in our GKE cluster and configure the agent to use it so Agent Runtime can remotely inspect and troubleshoot our Kubernetes cluster."`
- `"Set up Agent Platform Memory Bank so the agent automatically saves findings from each K8s investigation and remembers past incidents when troubleshooting new issues."`
- `"Give our agent its own SPIFFE agent identity (--agent-identity) on Agent Platform, attach SPIFFE OIDC tokens on MCP calls, enforce verification + Kubernetes Impersonate-User in k8s-mcp-server, and bind readonly RBAC directly to the agent's SPIFFE ID."`
- `"Create an AGENT_TO_ANYWHERE Agent Gateway with least-privilege AuthzPolicy rules allowing read-only MCP tools and denying restart_deployment and get_secret, bind Agent Runtime egress to it, and verify 403 DENIED enforcement in gateway_requests logs."`

#### Observability, Cost Budgets & Governance

- `"Enable OTel telemetry and EVENT_ONLY prompt/response capture on Agent Runtime, attach gs://prompts_store_agent/completions/, and verify Cloud Trace spans and Cloud Logging inference events."`
- `"Set up a Cloud Monitoring alert policy triggering when p99 investigation duration exceeds 120s or p99 token usage exceeds 50,000 tokens."`
- `"Create docs/governance/agent-governance.md documenting agent ownership, Gateway least-privilege permissions, Memory Bank allow/prohibit rules, PR approvals, eval gates, and telemetry access control."`
