# Kubernetes Troubleshooting Agent (`k8s-investigator`)

[![License](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg)](pyproject.toml)
[![CI](https://github.com/amritbh/k8s-troubleshooting-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/amritbh/k8s-troubleshooting-agent/actions/workflows/ci.yml)
[![PRs Welcome](https://img.shields.io/badge/PRs-welcome-brightgreen.svg)](CONTRIBUTING.md)
[![Blog & Portfolio](https://img.shields.io/badge/Blog-amrit.cloud%2Fblogs-0ea5e9.svg)](https://amrit.cloud/blogs)
[![LinkedIn](https://img.shields.io/badge/LinkedIn-Amrit_Bhattarai-0A66C2.svg)](https://www.linkedin.com/in/bamrit/)

Build and deploy a **production-grade Kubernetes Troubleshooting AI Agent** with **`$0` out-of-pocket cost** using **Google Cloud's `$300` free credits** (full transparent [cost breakdown](docs/cost-breakdown.md) included). **Zero coding required**: either run this repository as-is or recreate the entire project step-by-step from scratch using the ready-made natural-language prompts in [docs/prompts.md](docs/prompts.md) across **Google ADK**, **`agents-cli`**, **Vertex AI Agent Runtime**, **Cloud Run**, **GKE Autopilot**, **MCP**, **Vertex AI Memory Bank**, **SPIFFE Identity**, **Agent Gateway (`AuthzPolicy`)**, and **OpenTelemetry** (**Cloud Trace**, **Cloud Logging**, and **Cloud Monitoring**).

> **Author**: Amrit Bhattarai ([amrit.cloud/blogs](https://amrit.cloud/blogs) | [LinkedIn](https://www.linkedin.com/in/bamrit/)) | **Contributions**: Open for issues & pull requests via [CONTRIBUTING.md](CONTRIBUTING.md)

## 4-Pillar Production Roadmap

- **Pillar 1: BUILD (Complete)**:
  - [x] `agents-cli` + ADK setup (`app/agent.py`, `agents-cli-manifest.yaml`) alongside standalone `k8s-investigate` CLI & `--offline` deterministic analyzer.
  - [x] Log ingestion & tool-guided evidence extraction (`summarize_logs`, `detect_k8s_patterns`, `extract_timeline`, `search_logs`, `get_log_window`).
  - [x] Read-only Kubernetes cluster investigation tools (`src/k8s_investigator/k8s_tools.py`: `list_k8s_contexts`, `get_cluster_pods`, `get_pod_details`, `get_deployment_history`, `get_k8s_events`, `get_nodes_info`, `get_service_endpoints`, `fetch_pod_logs`).
  - [x] Structured boxed terminal incident output (`render_box`, `format_incident_report`) alongside Markdown and JSON.
  - [x] Evaluation suite (`tests/eval/datasets/basic-dataset.json`, `tests/eval/datasets/k8s-incidents-10.json`, `tests/eval/eval_config.yaml`) for LLM-as-judge grading via `agents-cli eval`.
- **Pillar 2: DEPLOY & SCALE (Complete)**:
  - [x] Scaffold & deploy to **Agent Runtime**, **Cloud Run**, and **GKE Autopilot** (`agents-cli scaffold enhance` + `agents-cli deploy`) with side-by-side Terraform in [deployment/terraform/](deployment/terraform/) and L4/L7 IP whitelisting in [troubleshooting/public-endpoint-ip-whitelisting.md](troubleshooting/public-endpoint-ip-whitelisting.md).
  - [x] **MCP** integration (`McpToolset`) via in-cluster GKE `k8s-mcp-server` for read-only cluster troubleshooting ([troubleshooting/mcp-gke-remote-access.md](troubleshooting/mcp-gke-remote-access.md)).
  - [x] **Memory Bank** (`--memory-bank`) and persistent session storage for cross-session incident memory ([troubleshooting/memory-bank-agent-runtime.md](troubleshooting/memory-bank-agent-runtime.md)).
- **Pillar 3: GOVERN (Complete)**:
  - [x] **SPIFFE Agent Identity** (`--agent-identity` for zero-trust workload identity + OIDC verification + GKE `Impersonate-User` RBAC; [troubleshooting/spiffe-agent-identity.md](troubleshooting/spiffe-agent-identity.md)).
  - [x] **Agent Gateway** (`--agent-gateway-egress` with `AGENT_TO_ANYWHERE` gateway + Cloud Armor/AuthzPolicy least-privilege allow/deny policies; [troubleshooting/agent-gateway-governance.md](troubleshooting/agent-gateway-governance.md)).
- **Pillar 4: OPTIMIZE (Complete)**:
  - [x] Observability with **Cloud Trace**, **Cloud Logging**, and **Cloud Monitoring** (`EVENT_ONLY` prompt capture, `gs://prompts_store_agent/completions/` JSONL archive, and `p99` token/duration budget alert policy; [troubleshooting/observability-and-governance.md](troubleshooting/observability-and-governance.md)).
  - [x] Governance specification and cost/budget planning ([docs/governance/agent-governance.md](docs/governance/agent-governance.md), [docs/cost-breakdown.md](docs/cost-breakdown.md)).

## Current Capabilities (All 4 Pillars Complete)

- **BUILD (ADK Agent, Log Indexing, Local K8s Tools, Boxed Reports & Eval)**:
  - **Log Ingestion & Indexing (`src/k8s_investigator/log_tools.py`)**: Parses plain-text, `[pod/container]`-prefixed, `klog`, and JSON-structured logs from files, directories, or `stdin`, indexing 1-based line numbers, source paths, timestamps, log levels, pods, and containers.
  - **Read-Only Live Kubernetes Tools (`src/k8s_investigator/k8s_tools.py`)**: `list_k8s_contexts`, `get_cluster_pods`, `get_pod_details`, `get_deployment_history`, `get_k8s_events`, `get_nodes_info`, `get_service_endpoints`, and `fetch_pod_logs`.
  - **Evidence-Grounded Reports & Deterministic Confidence (`src/k8s_investigator/models.py`, `confidence.py`)**: Produces structured Pydantic reports rendered as a **boxed terminal card** (`box`), **Markdown**, or **JSON** with verbatim `source:line_number` evidence, timelines, confidence breakdown, and remediation steps.
  - **Evaluation Suite (`tests/eval/`)**: Automated LLM-as-judge evaluation with `agents-cli eval run` (`k8s_root_cause_and_evidence`, `k8s_format_and_no_hallucination`, `k8s_tool_trajectory_and_grounding`).
- **DEPLOY & SCALE (Multi-Target Hosting, Remote GKE MCP & Memory Bank)**:
  - **Three Production Targets (`app/fast_api_app.py`, `Dockerfile`, `deployment/terraform/`)**: Unified serving across **Agent Runtime**, **Cloud Run**, and **GKE Autopilot** (`/run_sse`, `/a2a/app/`, `/api/stream_reasoning_engine`).
  - **In-Cluster GKE MCP Server (`k8s_mcp_server/`)**: Exposes read-only GKE inspection remotely so managed Vertex AI Agent Runtime investigates `k8s-agent-cluster` with zero local kubeconfig.
  - **Cross-Session Memory Bank (`app/app_utils/services.py`)**: `VertexAiMemoryBankService` + `PreloadMemoryTool` + `save_investigation_to_memory` remember past incident root causes and fixes across separate sessions.
- **GOVERN (SPIFFE Identity, Agent Gateway & IP Allowlisting)**:
  - **Zero-Trust SPIFFE Agent Identity (`--agent-identity`, `src/k8s_investigator/agent_identity.py`)**: Issues a platform SPIFFE ID verified by `k8s-mcp-server` (STS OIDC JWT + `X-SPIFFE-ID`) and forwarded via Kubernetes `Impersonate-User` to `ClusterRole/k8s-mcp-readonly`.
  - **Agent Gateway & Least-Privilege `AuthzPolicy` (`k8s-investigator-gateway`, `AGENT_TO_ANYWHERE`)**: Allows read-only MCP tools and `.googleapis.com` egress while explicitly blocking mutating and secret-reading tools (`restart_deployment`, `get_secret` -> `403 DENIED`), alongside L4/L7 `ALLOWED_CIDRS` IP allowlisting.
- **OPTIMIZE (OpenTelemetry, GCS Prompt Archive, Budget Alerts & Governance)**:
  - **Full OTel Observability**: Exports ADK spans (**Cloud Trace**), `EVENT_ONLY` prompt/response logs (**Cloud Logging** + `gs://prompts_store_agent/completions/` JSONL archive), and investigation duration/tool/token histograms (**Cloud Monitoring** with `p99` `> 120s` or `> 50,000` token alert policy).
  - **Formal Governance & Cost Transparency**: Production governance specification in [docs/governance/agent-governance.md](docs/governance/agent-governance.md) and real Google Cloud billing breakdown in [docs/cost-breakdown.md](docs/cost-breakdown.md).

See [docs/architecture.md](docs/architecture.md) for system architecture, request security, and application flow diagrams, [docs/cost-breakdown.md](docs/cost-breakdown.md) for real Google Cloud billing cost breakdown and budget planning, [docs/governance/agent-governance.md](docs/governance/agent-governance.md) for the enterprise agent governance specification, [docs/prompts.md](docs/prompts.md) for a ready-to-run prompt cookbook, and [troubleshooting/](troubleshooting/) for hands-on runbooks (including [kind ImagePullBackOff demo](troubleshooting/kind-imagepullbackoff-demo.md), [boxed incident output guide](troubleshooting/boxed-incident-report-output.md), [confidence scoring](troubleshooting/confidence-scoring.md), [OOMKilled repro & eval workflow](troubleshooting/oom-repro-and-evaluation-workflow.md), [Agent Runtime deployment](troubleshooting/agent-runtime-deployment.md), [Cloud Run deployment](troubleshooting/cloud-run-deployment.md), [GKE deployment](troubleshooting/gke-deployment.md), [public endpoint IP whitelisting](troubleshooting/public-endpoint-ip-whitelisting.md), [GKE MCP remote access](troubleshooting/mcp-gke-remote-access.md), [Vertex AI Memory Bank](troubleshooting/memory-bank-agent-runtime.md), [SPIFFE Agent Identity & GKE impersonation](troubleshooting/spiffe-agent-identity.md), [Agent Gateway & tool governance policies](troubleshooting/agent-gateway-governance.md), and [OpenTelemetry observability & budget alerting](troubleshooting/observability-and-governance.md)).

## Setup

### 1. Install Dependencies

```bash
uv sync --dev
```

### 2. (From Scratch) Create a Google Account & Claim the $300 Google Cloud Credit

If you are starting from scratch and want to run the agent on Vertex AI using Google Cloud's $300 Free Trial credits:

1. **Create a Google Account**: Sign up at [accounts.google.com](https://accounts.google.com/signup) if you don't already have one.
2. **Activate the $300 Free Trial**:
   - Visit [cloud.google.com/free](https://cloud.google.com/free) and click **Start free**.
   - Sign in with your Google account and complete billing verification (Google Cloud requires a credit/debit card for identity verification).
   - Once activated, you receive **$300 in free Google Cloud credits** (valid for 90 days).
3. **Create a GCP Project & Link Billing**:
   - In the [Google Cloud Console](https://console.cloud.google.com/), create a new project (for example, `k8s-investigation-agent`).
   - Confirm your billing account is linked to that project (**Billing -> Account Management**).
   - **Important for Vertex AI Gemini models**: Newer Gemini models on Vertex AI (such as `gemini-3.8-flash`) require upgrading your billing account from *Free Trial* to a **paid billing account** (otherwise Vertex AI returns `403 PERMISSION_DENIED`). Upgrading does **not** discard your $300 credits; remaining credits are still consumed before your card is billed. *(Tip: set a budget alert in **Billing -> Budgets & alerts** so you're notified before credits run out.)*
4. **Authenticate Locally & Enable the Vertex AI API**:
   - Install the [Google Cloud CLI (`gcloud`)](https://cloud.google.com/sdk/docs/install), then run:
     ```bash
     gcloud auth login
     gcloud config set project <your-gcp-project-id>
     gcloud auth application-default login
     gcloud services enable aiplatform.googleapis.com --project=<your-gcp-project-id>
     ```
   - Or authenticate interactively via `agents-cli`:
     ```bash
     agents-cli login -i
     ```

### 3. Configure Environment Authentication

Configure authentication using either **Vertex AI (Google Cloud ADC)** or an **AI Studio API key**:

- **Option A: Vertex AI via `agents-cli login` / ADC**:
  Copy `app/.env.example` to `app/.env` and set your GCP project ID:
  ```bash
  cp app/.env.example app/.env
  ```
  ```ini
  GOOGLE_GENAI_USE_VERTEXAI=TRUE
  GOOGLE_CLOUD_PROJECT=your-gcp-project-id
  GOOGLE_CLOUD_LOCATION=global
  ```
  *(Ensure no stale `GEMINI_API_KEY` is exported in your shell, as it overrides ADC.)*

- **Option B: AI Studio API key (no GCP billing setup required)**:
  Create a key at [aistudio.google.com](https://aistudio.google.com/) and export it:
  ```bash
  export GEMINI_API_KEY="your-api-key"
  ```

## Usage

### Option 1: `agents-cli` (ADK Toolchain)

```bash
# Inspect project configuration
agents-cli info

# Run a single investigation prompt
agents-cli run "Investigate examples/oom_crashloop.log and explain the root cause with line-numbered evidence"

# Launch the interactive ADK playground UI
agents-cli playground
```

### Option 2: Standalone `k8s-investigate` CLI

```bash
# Analyze a log file with Gemini (defaults to boxed incident card output; supports box, markdown, json)
uv run k8s-investigate examples/oom_crashloop.log --verbose

# Ask a targeted question and output Markdown or JSON
uv run k8s-investigate examples/oom_crashloop.log \
  --query "Why did orders-api fail readiness probes?" \
  --format markdown

# Pipe logs directly from kubectl
kubectl logs deploy/orders-api --all-containers --timestamps | uv run k8s-investigate -

# Run deterministic offline analysis (no API key required)
uv run k8s-investigate examples/oom_crashloop.log --offline --verbose
```

## Python API

```python
from k8s_investigator.agent import K8sInvestigationAgent
from k8s_investigator.log_tools import LogStore
from k8s_investigator.models import render_markdown

store = LogStore.from_files(["examples/oom_crashloop.log"])
agent = K8sInvestigationAgent()
report = agent.investigate(store, offline=True)
print(render_markdown(report))
```

## Running Tests & Evaluation

```bash
# Unit & CLI tests
uv run pytest tests/unit tests/test_*.py -v

# Full integration suite (ADK SSE, A2A, Agent Card, Reasoning Engine routes)
unset GEMINI_API_KEY GOOGLE_API_KEY
uv run pytest tests/unit tests/integration -v

# LLM-as-judge evaluation with agents-cli
# (Update judge_model project ID in tests/eval/eval_config.yaml to match your GCP project)
agents-cli eval run \
  --dataset tests/eval/datasets/basic-dataset.json \
  --config tests/eval/eval_config.yaml \
  --region global
```

## Production Deployment Targets (`agent_runtime` vs `cloud_run` vs `gke`)

This repository keeps Terraform configurations for all three `agents-cli` production deployment targets side-by-side under [deployment/terraform/](deployment/terraform/) from a single unified container entrypoint ([app/fast_api_app.py](app/fast_api_app.py) + [Dockerfile](Dockerfile)) serving ADK SSE (`/run_sse`), A2A (`/a2a/app/`), Reasoning Engine adapter routes (`/api/stream_reasoning_engine`), and `ALLOWED_CIDRS` middleware, so switching targets never discards earlier infrastructure definitions:

| Dimension | Agent Runtime (`agent_runtime`) | Cloud Run (`cloud_run`) | GKE Autopilot (`gke`) |
| --- | --- | --- | --- |
| **Control Plane** | Fully managed Vertex AI / Gemini Platform | Managed serverless containers | Private GKE Autopilot Kubernetes cluster (`k8s-agent-cluster`) |
| **Endpoint & UI** | `:streamQuery`, Vertex AI Console Playground, Dashboard & Sessions | Public or IAM HTTPS URL, `/run_sse`, `/a2a/app/`, `/dev-ui/` | Cluster `LoadBalancer` IP / Ingress / `kubectl port-forward` |
| **Scaling & Billing** | Platform autoscaling (`0..10`), pay per session/compute | Request or instance autoscaling (`0..10`), fast cold starts | Kubernetes HPA (`2..10` pods) + VPA + Autopilot node auto-provisioning + PDB |
| **Networking** | Managed runtime (optional PSC attachment for private VPC) | Direct VPC egress (`k8s-agent-prod-vpc`) + Cloud NAT + `ALLOWED_CIDRS` | Private VPC (`k8s-investigator-network`), private nodes, internal firewall & Cloud NAT |
| **Identity & Access** | Cloud IAM + platform-issued **SPIFFE Agent Identity** (`--agent-identity`, OIDC -> GKE `Impersonate-User`) | Cloud IAM (`roles/run.invoker`) or public + `ALLOWED_CIDRS` IP allowlist | GKE Workload Identity (`iam.gke.io/gcp-service-account`), zero static keys |
| **Terraform Dir** | [deployment/terraform/agent_runtime/](deployment/terraform/agent_runtime/) | [deployment/terraform/cloud_run/](deployment/terraform/cloud_run/) | [deployment/terraform/gke/](deployment/terraform/gke/) (plus optional behind-the-scenes YAML mirrors in [deployment/k8s-manifests/GUIDE.md](deployment/k8s-manifests/GUIDE.md)) |
| **Runbook** | [troubleshooting/agent-runtime-deployment.md](troubleshooting/agent-runtime-deployment.md) | [troubleshooting/cloud-run-deployment.md](troubleshooting/cloud-run-deployment.md) | [troubleshooting/gke-deployment.md](troubleshooting/gke-deployment.md) |

### Usage Commands

```bash
unset GEMINI_API_KEY GOOGLE_API_KEY

# 1. Deploy to managed Vertex AI Agent Runtime
agents-cli deploy -d agent_runtime --project k8s-investigation-agent-517622

# 2. Deploy to Cloud Run (public demo with ALLOWED_CIDRS='*', or restrict to your IP)
agents-cli deploy -d cloud_run --project k8s-investigation-agent-517622 --env-vars ALLOWED_CIDRS='*'

# 3. Deploy to Private GKE Autopilot (k8s-agent-cluster)
agents-cli deploy -d gke --project k8s-investigation-agent-517622 --cluster-name k8s-agent-cluster --env-vars ALLOWED_CIDRS='*'
```

> To lock down all public endpoints (GKE External LoadBalancer + Cloud Run URL) so only your IP can access them, follow [troubleshooting/public-endpoint-ip-whitelisting.md](troubleshooting/public-endpoint-ip-whitelisting.md).

### Benefits & When to Choose Each Target

1. **Agent Runtime (`agent_runtime`)**
   - **Benefits**: Zero container orchestration or ingress management, native **Gemini Platform Playground**, built-in `VertexAiSessionService`, and out-of-the-box OpenTelemetry token/latency dashboards.
   - **Best use cases**: Fast path to production for Vertex AI / Gemini Enterprise teams, internal SRE chat bots, and managed multi-turn agent sessions without maintaining Kubernetes or VPC ingress.
2. **Cloud Run (`cloud_run`)**
   - **Benefits**: Scale-to-zero HTTP service with fast rollouts (`gcloud run deploy`), full control over custom VPC egress (`k8s-agent-prod-vpc`), Cloud NAT, IAM or public URLs, and app-layer `ALLOWED_CIDRS` filtering.
   - **Best use cases**: Public demos, webhook-driven alert responders (PagerDuty / Slack / Alertmanager), or API services that need predictable serverless scaling and custom VPC egress.
3. **GKE Autopilot (`gke`)**
   - **Benefits**: Full Kubernetes control (HPA, VPA, PodDisruptionBudgets, node auto-provisioning, internal/external LoadBalancers, Ingress/Gateway) with private nodes and keyless **Workload Identity**, plus direct in-VPC reachability to neighboring cluster workloads.
   - **Best use cases**: Platform teams running agents inside existing Kubernetes estates, high-concurrency workloads needing custom pod scheduling/networking policies, or live in-cluster troubleshooting alongside production microservices.

## Cleanup & Teardown (Stop Billing Charges)

Once you finish testing, remove any deployed cloud and local resources so you do not keep paying hourly charges (especially Cloud NAT gateways and GKE clusters):

```bash
export PROJECT_ID="<your-gcp-project-id>"
export REGION="us-east1"
```

### 1. Delete Agent Runtime Deployment

Delete the Reasoning Engine from **Cloud Console -> Gemini Platform -> Agents -> Deployments** (three-dots menu -> **Delete**), or via REST (`?force=true` also deletes child sessions):

```bash
export ENGINE_PATH="projects/<project-number>/locations/${REGION}/reasoningEngines/<engine-id>"
curl -sS -X DELETE \
  -H "Authorization: Bearer $(gcloud auth print-access-token)" \
  "https://${REGION}-aiplatform.googleapis.com/v1/${ENGINE_PATH}?force=true"
```

### 2. Delete Cloud Run Service, Custom VPC & Cloud NAT

```bash
# Delete the Cloud Run service
gcloud run services delete k8s-investigator --region="$REGION" --project="$PROJECT_ID"

# Delete Cloud NAT, Cloud Router, subnet, and VPC in order
gcloud compute routers nats delete k8s-agent-nat --router=k8s-agent-router --region="$REGION" --project="$PROJECT_ID"
gcloud compute routers delete k8s-agent-router --region="$REGION" --project="$PROJECT_ID"
gcloud compute networks subnets delete k8s-agent-egress-subnet --region="$REGION" --project="$PROJECT_ID"
gcloud compute networks delete k8s-agent-prod-vpc --project="$PROJECT_ID"

# Optional: remove Cloud Run source build Artifact Registry repo
gcloud artifacts repositories delete cloud-run-source-deploy --location="$REGION" --project="$PROJECT_ID"
```

### 3. Delete GKE Cluster & Terraform Resources

```bash
# Destroy GKE Autopilot cluster, VPC, NAT, Artifact Registry, IAM, and K8s resources
terraform -chdir=deployment/terraform/gke destroy -var="project_id=$PROJECT_ID"
```

*(If you ran `terraform apply` inside `deployment/terraform/cloud_run/` or `deployment/terraform/agent_runtime/`, run `terraform -chdir=... destroy -var="project_id=$PROJECT_ID"` there as well.)*

### 4. Delete Local `kind` Cluster

```bash
kind delete cluster --name demo-cluster
```

### 5. Full Demo Cleanup (Optional)

If you created a dedicated GCP project solely for this walkthrough, deleting the project removes all remaining logs, buckets, images, and APIs in one step:

```bash
gcloud projects delete "$PROJECT_ID"
```

---

## Contributing, Security & License

Contributions, bug reports, evaluation scenarios, and documentation improvements are welcome!

- **Contributing Guide**: [CONTRIBUTING.md](CONTRIBUTING.md) (local offline workflow, test commands, secret/IP hygiene, PR process)
- **Security Policy**: [SECURITY.md](SECURITY.md)
- **Code of Conduct**: [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md)
- **Governance Contract**: [docs/governance/agent-governance.md](docs/governance/agent-governance.md)
- **License**: [Apache License 2.0](LICENSE)
- **Author**: Amrit Bhattarai ([Blog & Portfolio](https://amrit.cloud/blogs) | [LinkedIn](https://www.linkedin.com/in/bamrit/))
