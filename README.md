# Kubernetes Troubleshooting Agent (`k8s-investigator`)

A Python Kubernetes investigation agent evolving from local log analysis into a production-ready agent on **Google Cloud Gemini Platform** using **Google ADK** and **`agents-cli`**.

## 4-Pillar Production Roadmap

- **Pillar 1: BUILD (In Progress / Foundation Complete)**:
  - [x] `agents-cli` + ADK setup (`app/agent.py`, `agents-cli-manifest.yaml`) alongside standalone `k8s-investigate` CLI & `--offline` deterministic analyzer.
  - [x] Log ingestion & tool-guided evidence extraction (`summarize_logs`, `detect_k8s_patterns`, `extract_timeline`, `search_logs`, `get_log_window`).
  - [x] Read-only Kubernetes cluster investigation tools (`src/k8s_investigator/k8s_tools.py`: `list_k8s_contexts`, `get_cluster_pods`, `get_pod_details`, `get_deployment_history`, `get_k8s_events`, `get_nodes_info`, `get_service_endpoints`, `fetch_pod_logs`).
  - [x] Structured boxed terminal incident output (`render_box`, `format_incident_report`) alongside Markdown and JSON.
  - [x] 10-case evaluation suite (`tests/eval/datasets/k8s-incidents-10.json`, `tests/eval/eval_config.yaml`) for LLM-as-judge grading via `agents-cli eval`.
- **Pillar 2: DEPLOY & SCALE (Planned)**:
  - [ ] Scaffold & deploy to **Agent Runtime**, **Cloud Run**, and **GKE** (`agents-cli scaffold enhance` + `agents-cli deploy`).
  - [ ] **MCP** integration (`McpToolset`) for secure, standardized Kubernetes cluster access.
  - [ ] **Memory Bank** (`--memory-bank`) and persistent session storage for cross-session incident memory.
- **Pillar 3: GOVERN (Planned)**:
  - [ ] **SPIFFE Agent Identity** (`--agent-identity` for zero-trust workload identity without static keys).
  - [ ] **Agent Gateway** (`--agent-gateway-egress` / `--agent-gateway-ingress`) with explicit approved/denied tool policies.
- **Pillar 4: OPTIMIZE (Planned)**:
  - [ ] Observability with **Cloud Trace**, **Cloud Logging**, and **Cloud Monitoring** (`--otel-to-cloud`) plus BigQuery Agent Analytics (`--bq-analytics`).
  - [ ] Governance documentation and cost optimization using token & duration budgets.

## Current Capabilities (Pillar 1: BUILD)

- **Log Ingestion & Indexing (`src/k8s_investigator/log_tools.py`)**:
  - Parses plain-text, `[pod/container]`-prefixed, `klog`, and JSON-structured logs from files, directories, or `stdin`.
  - Indexes every line with 1-based line numbers, source file paths, timestamps, log levels, pods, and containers.
- **Read-Only Live Kubernetes Tools (`src/k8s_investigator/k8s_tools.py`)**:
  - `list_k8s_contexts`, `get_cluster_pods`, `get_pod_details`, `get_deployment_history`, `get_k8s_events`, `get_nodes_info`, `get_service_endpoints`, and `fetch_pod_logs` (which streams live or `--previous` logs directly into the session `LogStore` for pattern/timeline analysis).
- **Evidence-Grounded Reports (`src/k8s_investigator/models.py`)**:
  - Outputs structured Pydantic reports (`InvestigationReport`) rendered as a **boxed terminal card** (`box`), **Markdown**, or **JSON**, citing verbatim `source:line_number` evidence, timelines, and remediation steps.
- **Evaluation (`tests/eval/datasets/basic-dataset.json`)**:
  - Ready for LLM-as-judge evaluation with `agents-cli eval run` (`FINAL_RESPONSE_QUALITY`, `TOOL_USE_QUALITY`, `GROUNDING`).

See [docs/architecture.md](docs/architecture.md) for system architecture and flow diagrams, and [troubleshooting/](troubleshooting/) for hands-on test runbooks (including [kind ImagePullBackOff demo](troubleshooting/kind-imagepullbackoff-demo.md), [boxed incident output guide](troubleshooting/boxed-incident-report-output.md), [confidence scoring](troubleshooting/confidence-scoring.md), and [OOMKilled repro & 5-step eval guide](troubleshooting/oom-repro-and-evaluation-workflow.md)).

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
uv run pytest -v

# LLM-as-judge evaluation with agents-cli
# (Update judge_model project ID in tests/eval/eval_config.yaml to match your GCP project)
agents-cli eval run \
  --dataset tests/eval/datasets/basic-dataset.json \
  --config tests/eval/eval_config.yaml \
  --region global
```
