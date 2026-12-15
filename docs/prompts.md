# Prompts & Cookbook for `k8s-investigator`

This guide collects ready-to-use prompts for running `k8s-investigator` locally, troubleshooting live Kubernetes clusters (`kind` or GKE), driving your coding agent through `agents-cli` skills (evaluations and deployments), and querying live Cloud endpoints.

## Before You Run Prompts

If you authenticate via Google Cloud Vertex AI (Application Default Credentials in `app/.env`), unset any `GEMINI_API_KEY` or `GOOGLE_API_KEY` in your shell so Vertex AI ADC takes precedence:

```bash
unset GEMINI_API_KEY GOOGLE_API_KEY
```

*(If you use an AI Studio API key instead without GCP billing setup, keep `export GEMINI_API_KEY="<your-key>"`.)*

---

## 1. Local Log File & Pasted-Log Prompts

Use these prompts against the bundled samples in [examples/](../examples/) or any pod logs you paste directly.

### Bundled Sample Logs (`agents-cli run`)

```bash
# OOMKilled + CrashLoopBackOff investigation
agents-cli run "Investigate examples/oom_crashloop.log and explain the root cause with line-numbered evidence"

# ImagePullBackOff causing downstream CoreDNS failure
agents-cli run "Investigate examples/imagepull_dns.log. What is the primary failure and how does it relate to the DNS error?"
```

### Pasted Log Snippets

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

### Standalone CLI (`k8s-investigate`) & Offline Mode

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

---

## 2. Live Kubernetes Cluster Prompts (`kind` or GKE)

Once your local `kind` cluster (`demo-cluster`) or cloud cluster context is reachable via `kubectl`, try these prompts:

### Discover Contexts & Broken Pods

```bash
# List contexts and inspect failing pods in a specific cluster & namespace
agents-cli run "Investigate failing pods in context kind-demo-cluster namespace default, including deployment history and events"
```

### Single-Pod Failure (`ImagePullBackOff` or Silent `OOMKilled`)

```bash
# ImagePullBackOff demo (broken image deployment)
agents-cli run "Identify issue with the failing nginx pod in context kind-demo-cluster namespace default and check events and deployment history"

# Silent MySQL OOMKilled repro (examples/payments-db-deployment.yaml)
agents-cli run "Identify the issue with pod payments-db in context kind-demo-cluster namespace default"
```

### Node Conditions, Taints & Resource Pressure (`get_nodes_info`)

```bash
# Inspect nodes for MemoryPressure, DiskPressure, PIDPressure, NotReady, taints, and live usage
agents-cli run "Check node health, pressure conditions, allocatable capacity, and cordoned/tainted status in context kind-demo-cluster"
```

### Service Selector & Endpoint Health (`get_service_endpoints`)

```bash
# Diagnose 503s or missing endpoints behind a Kubernetes Service
agents-cli run "Check if services in namespace default on context kind-demo-cluster have healthy ready endpoints or selector mismatches"
```

---

## 3. Coding-Agent Prompts (`agents-cli` Skills Workflow)

If you use a coding agent configured with `agents-cli` skills (`google-agents-cli-adk-code`, `google-agents-cli-eval`, `google-agents-cli-deploy`), you can use natural-language prompts instead of memorizing CLI flags:

### Adding Read-Only Tools

- `"Add a tool called get_deployment_history so the agent can analyze recent image, resource, or env changes in a pod's Deployment."`
- `"Add a tool called get_nodes_info to inspect node conditions, pressure states, allocatable capacity, taints, and live resource usage."`
- `"Add a tool called get_service_endpoints so the agent can detect services with no endpoints or NotReady pods."`

### Evaluation Dataset Synthesis, Trace Generation & Grading

- **Synthesize incident cases**:
  `"Synthesize 10 Kubernetes incident test cases for our evaluation dataset related to OOMKilled, CPU throttling, container crash, CrashLoopBackOff, node MemoryPressure, node NotReady, readiness probe failure, incorrect resource requests/limits, service has no endpoints, and service routes to unhealthy pods."`
- **Run agent on dataset**:
  `"Execute the agent on our test dataset tests/eval/datasets/basic-dataset.json and generate traces."`
- **Grade traces and inspect scorecard**:
  `"Grade the recorded traces against tests/eval/eval_config.yaml and show me the test scorecard."`

### Multi-Target Production Deployment & Hardening

- **Vertex AI Agent Runtime**:
  `"Set the deployment target to agent_runtime, run pre-deploy evaluation, and deploy to our GCP project."`
- **Cloud Run + Custom VPC**:
  `"Keep agent_runtime config preserved, configure cloud_run with custom VPC egress and Cloud NAT, and deploy publicly with ALLOWED_CIDRS='*'."`
- **GKE Autopilot + External LoadBalancer**:
  `"Configure gke deployment on cluster k8s-agent-cluster while keeping all three deploy targets, expose via External LoadBalancer, and deploy."`
- **Lock down public endpoints**:
  `"Restrict our live GKE LoadBalancer and Cloud Run public endpoints so only my current IP is whitelisted without committing personal IPs to git."`

---

## 4. Querying Live Deployed Endpoints

### Interactive Playgrounds & Web UIs

- **Cloud Run / GKE ADK Web UI** (from an allowlisted IP):
  Open `https://<CLOUD_RUN_URL>/dev-ui/` or `http://<GKE_EXTERNAL_IP>:8080/dev-ui/` and ask:
  `"Hey what can you do ?"`
  followed by:
  `"Investigate these pasted logs: 2026-12-14T10:00:01Z WARN kubelet Pod api-7f State: Terminated Reason: OOMKilled ExitCode: 137"`

### CLI (`agents-cli run --url`) & `curl` Against Remote Targets

```bash
# 1. Vertex AI Agent Runtime (uses IAM / ADC)
agents-cli run \
  --url "https://us-east1-aiplatform.googleapis.com/v1/projects/<project-number>/locations/us-east1/reasoningEngines/<engine-id>" \
  --mode agent_runtime \
  "Investigate these pasted logs: 2026-12-14T10:00:01Z ERROR kernel Out of memory: Killed process 88 (java)"

# 2. Cloud Run (A2A mode)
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

---

## 5. Build-From-Scratch Prompts (Rebuilding This Project Step by Step)

If you are starting from an empty directory with `agents-cli` installed in your coding agent, use these prompts in order to recreate this project cleanly:

### Stage 1: Project Setup & Scaffolding (Pillar 1 - BUILD)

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

### Stage 2: Local Cluster Testing (`kind`) & Hallucination Fixes

6. **Reproduce `ImagePullBackOff` on `kind`**:
   > `"Create a local kind cluster named demo-cluster, deploy a broken nginx image (nginxabc:123) that enters ImagePullBackOff, and verify the agent diagnoses it using cluster events, pod details, and deployment history."`
7. **Reproduce silent `OOMKilled` (`payments-db`)**:
   > `"Deploy a MySQL pod with an insufficient 128Mi memory limit so kubelet logs show no OOM string, verify our get_pod_details and get_nodes_info tools catch Exit Code 137 / OOMKilled instead of hallucinating, and document the workflow."`

### Stage 3: LLM-as-Judge Evaluation Workflow

8. **Synthesize scenarios and configure grading criteria**:
   > `"Synthesize Kubernetes incident evaluation test cases covering OOMKilled, CrashLoopBackOff, ImagePullBackOff, node MemoryPressure, readiness probe failure, and service endpoint issues. Configure tests/eval/eval_config.yaml with custom LLM-as-judge rubrics for root cause evidence, boxed format compliance, and tool trajectory."`
9. **Generate traces, grade, and iterate**:
   > `"Run agents-cli eval run on our dataset, inspect the trace scorecard, fix any failing cases or missing tools, and re-run until every metric scores 4.5+ out of 5."`

### Stage 4: Multi-Target Production Deployments (Pillar 2 - DEPLOY & SCALE)

10. **Deploy to Vertex AI Agent Runtime**:
    > `"Set agent_runtime as the deployment target, pass pre-deploy evals, enable required APIs (including cloudresourcemanager.googleapis.com for telemetry), deploy to Vertex AI Agent Engine, and verify with CLI, REST :streamQuery, and Cloud Console Playground."`
11. **Deploy to Cloud Run (preserving `agent_runtime`)**:
    > `"Preserve the agent_runtime Terraform config in its own directory, switch deployment target to cloud_run with a custom VPC, Private Google Access egress subnet, Cloud Router/NAT, and AllowedCidrsMiddleware in app/fast_api_app.py, then deploy publicly with ALLOWED_CIDRS='*' for verification."`
12. **Deploy to GKE Autopilot (preserving all 3 targets)**:
    > `"Preserve agent_runtime and cloud_run configs side-by-side alongside gke in deployment/terraform/, configure a private GKE Autopilot cluster with Workload Identity, HPA, PDB, and External LoadBalancer, and add target comparison + teardown steps to README.md."`

### Stage 5: Network Hardening & IP Allowlisting (Pillar 3 - GOVERN)

13. **Restrict public endpoints to your own IP**:
    > `"Add load_balancer_source_ranges and automatic external_traffic_policy = 'Local' to the GKE Service Terraform, ignore *.auto.tfvars in .gitignore, apply your IPv4/IPv6 allowlist across both GKE LoadBalancer and Cloud Run without committing personal IPs to git, and document the architecture and runbooks."`
