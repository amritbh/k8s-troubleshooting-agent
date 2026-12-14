# Kubernetes Troubleshooting Agent (`k8s-investigator`)

A Python Kubernetes investigation agent built with **Google ADK** (`agents-cli`) and `google-genai`.

## Current Status: Manual Log-Based Investigation (v0.1)

At this stage, the investigation workflow is **manual-input driven**—you supply Kubernetes logs (from files, directories, or piped `kubectl logs` / `stdin`), and the agent investigates them step by step to produce a structured root-cause analysis backed by verbatim supporting evidence and exact line numbers.

### What Has Been Implemented So Far

- **Log Ingestion & Indexing (`src/k8s_investigator/log_tools.py`)**:
  - Parses plain-text, `[pod/container]`-prefixed, `klog`, and JSON-structured logs from files, directories, or `stdin`.
  - Indexes every line with 1-based line numbers, source file paths, timestamps, log levels, pods, and containers.
- **Tool-Driven Investigation Loop (`src/k8s_investigator/agent.py` & `src/k8s_investigator/adk_agent.py`)**:
  - Instead of stuffing full logs into a single prompt, the agent inspects logs incrementally via tools:
    - `summarize_logs`: Line counts, sources, time span, log-level breakdown, pods, and containers.
    - `detect_k8s_patterns`: Matches common Kubernetes & runtime signatures (`OOMKilled`, `CrashLoopBackOff`, `ImagePullBackOff`, `CreateContainerConfigError`, probe failures, node pressure/evictions, scheduling failures, DNS/network errors, RBAC 403, TLS errors, volume mount failures, panics/tracebacks).
    - `extract_timeline`: Chronological timeline of errors, warnings, and state transitions.
    - `search_logs`: Keyword/regex search with configurable context lines.
    - `get_log_window`: Verbatim line windows for inspecting stack traces and surrounding events.
- **Evidence-Grounded Reports (`src/k8s_investigator/models.py`)**:
  - Outputs structured Pydantic reports (`InvestigationReport`) rendered as **Markdown** or **JSON**, including Executive Summary, Primary Root Cause, Detailed Findings with verbatim `source:line_number` evidence, Incident Timeline, Recommended Next Steps, and Investigation Trace.
- **Two Ways to Run**:
  - **`agents-cli` / ADK (`app/agent.py` + `agents-cli-manifest.yaml`)**: Interactive playground (`agents-cli playground`) and non-interactive runs (`agents-cli run "..."`) with session-stateful log loading (`load_logs_from_path`, `load_logs_from_text`).
  - **Standalone CLI (`k8s-investigate`)**: Direct CLI supporting files, directories, piped `stdin`, targeted queries, JSON/Markdown output, and `--offline` deterministic analysis without external LLM calls.
- **Vertex AI & Test Suite**:
  - Configured for Vertex AI (`gemini-3.5-flash` via `app/.env` + Google Cloud ADC) as well as AI Studio (`GEMINI_API_KEY`).
  - Unit and CLI tests under `tests/` (`pytest`).

## Roadmap (Next Phases)

As the project progresses beyond manual log inputs, planned milestones include:

1. **Live Kubernetes Cluster Investigation**:
   - Connect directly to live clusters (via Kubernetes Python client / `kubectl` / MCP tools) so the agent can autonomously fetch pod/node status, Kubernetes events, container logs (`--previous`), and resource manifests during an incident.
2. **Memory Management**:
   - Persist session context, past incident findings, cluster topology knowledge, and troubleshooting runbooks across investigations so the agent learns from historical incidents.
3. **Observability & Evaluation**:
   - Instrument the agent with OpenTelemetry tracing, structured logs, token/latency tracking, and repeatable evaluation datasets (`agents-cli eval`) to monitor investigation accuracy and tool-use quality.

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
   - **Important for Vertex AI Gemini models**: Newer Gemini models on Vertex AI (such as `gemini-3.5-flash`) require upgrading your billing account from *Free Trial* to a **paid billing account** (otherwise Vertex AI returns `403 PERMISSION_DENIED`). Upgrading does **not** discard your $300 credits—remaining credits are still consumed before your card is billed. *(Tip: set a budget alert in **Billing -> Budgets & alerts** so you're notified before credits run out.)*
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

- **Option A — Vertex AI via `agents-cli login` / ADC**:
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

- **Option B — AI Studio API key (no GCP billing setup required)**:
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
# Analyze a log file with Gemini
uv run k8s-investigate examples/oom_crashloop.log --verbose

# Ask a targeted question and output JSON
uv run k8s-investigate examples/oom_crashloop.log \
  --query "Why did orders-api fail readiness probes?" \
  --format json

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

## Running Tests

```bash
uv run pytest -v
```
