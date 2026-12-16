# Architecture and Application Flow

This document explains how `k8s-investigator` works from local CLI troubleshooting all the way to multi-target production deployment on Google Cloud (**Vertex AI Agent Runtime**, **Cloud Run**, and **GKE Autopilot**) with OpenTelemetry observability and defense-in-depth IP whitelisting.

## Why the Project Is Built This Way

When you troubleshoot a broken Kubernetes pod, logs can grow to thousands of lines, and the details that matter sit inside timestamps, exit codes, events, node conditions, and deployment diffs rather than a single error string. Dumping an entire log file into one prompt wastes tokens and makes it easy for a model to guess line numbers or confuse symptoms with root causes.

To avoid that, `k8s-investigator` keeps raw logs inside an indexed in-memory store (`LogStore`) and gives the model focused inspection and read-only cluster tools instead. Both the ADK agent (`agents-cli` / FastAPI server) and the standalone CLI (`k8s-investigate`) share that same log indexing, pattern catalog, confidence scorer, boxed incident renderer, and read-only `kubectl` layer.

---

## 1. High-Level System Architecture

```mermaid
flowchart TD
    User["Engineer / Operator"]

    subgraph Entrypoints["Entrypoints & Serving"]
        AgentsCLI["agents-cli (run / playground / eval)"]
        FastAPIServer["app/fast_api_app.py (ADK SSE, A2A, Web UI, RE Proxy)"]
        StandaloneCLI["k8s-investigate CLI (files / stdin / --offline)"]
        PythonAPI["Python API (K8sInvestigationAgent)"]
    end

    subgraph Agents["Agent & Scoring Layer"]
        ADKAgent["ADK LlmAgent (app/agent.py -> k8s_investigation_agent)"]
        GenAILoop["K8sInvestigationAgent LLM Loop (agent.py)"]
        OfflineEngine["Deterministic Offline Analyzer (_investigate_offline)"]
        ConfidenceScorer["Deterministic Confidence Scorer (confidence.py)"]
    end

    subgraph Tools["16 ADK Tools & State"]
        SessionState["ADK ToolContext.state (k8s_log_records, k8s_signals)"]
        LogTools["LogStore Tools (log_tools.py: 7 ingestion/query tools)"]
        K8sTools["Read-Only kubectl Tools (k8s_tools.py: 8 cluster tools)"]
        ReportTool["format_incident_report (models.py boxed renderer)"]
    end

    subgraph External["External Dependencies & Telemetry"]
        VertexAI["Vertex AI / AI Studio (gemini-3.8-flash)"]
        K8sCluster["Kubernetes Cluster (kubectl get / top / logs / events)"]
        CloudObs["Cloud Trace, Cloud Logging & GCS Completions"]
    end

    User --> AgentsCLI
    User --> FastAPIServer
    User --> StandaloneCLI
    User --> PythonAPI

    AgentsCLI --> ADKAgent
    FastAPIServer --> ADKAgent
    StandaloneCLI --> GenAILoop
    StandaloneCLI --> OfflineEngine
    PythonAPI --> GenAILoop
    PythonAPI --> OfflineEngine

    ADKAgent --> SessionState
    ADKAgent --> LogTools
    ADKAgent --> K8sTools
    ADKAgent --> ReportTool
    ReportTool --> ConfidenceScorer

    GenAILoop --> LogTools
    OfflineEngine --> LogTools
    OfflineEngine --> ConfidenceScorer

    ADKAgent --> VertexAI
    GenAILoop --> VertexAI
    K8sTools --> K8sCluster
    FastAPIServer --> CloudObs
```

### Main Components

- **ADK & Unified FastAPI Server (`app/agent.py`, `app/fast_api_app.py`, `src/k8s_investigator/adk_agent.py`)**: Exports `root_agent` (`k8s_investigation_agent`) and serves ADK SSE (`/run_sse`), interactive ADK Web UI (`/dev-ui/`), A2A JSON-RPC (`/a2a/app/`, AgentCard at `/a2a/app/.well-known/agent-card.json`), and Reasoning Engine playground proxy routes (`/api/stream_reasoning_engine`) behind `AllowedCidrsMiddleware`.
- **Standalone Runner (`src/k8s_investigator/agent.py`, `src/k8s_investigator/cli.py`)**: Provides `k8s-investigate` for local files, directories, piped `stdin`, boxed terminal cards, Markdown, JSON, and `--offline` execution with no API calls.
- **Log Store (`src/k8s_investigator/log_tools.py`)**: Parses plain-text logs, `[pod/container]` prefixes, `klog` timestamps, and JSON log lines into `LogEntry` records with 1-based line numbers. Exposes `load_logs_from_path`, `load_logs_from_text`, `summarize_logs`, `detect_k8s_patterns`, `search_logs`, `get_log_window`, and `extract_timeline`.
- **Read-Only Cluster Tools (`src/k8s_investigator/k8s_tools.py`)**: Wraps 8 read-only `kubectl` operations (`list_k8s_contexts`, `get_cluster_pods`, `get_pod_details`, `get_deployment_history`, `get_k8s_events`, `get_nodes_info`, `get_service_endpoints`, `fetch_pod_logs`) with a 15-second timeout and structured JSON parsing. No mutating operations are exposed.
- **Deterministic Confidence & Box Renderer (`src/k8s_investigator/confidence.py`, `src/k8s_investigator/models.py`)**: Computes an evidence-backed confidence score (`compute_confidence_score`) from `after_tool_callback` tool signals and renders structured boxed incident reports via `format_incident_report`.

---

## 2. Application Flow (ADK and `agents-cli`)

The diagram below traces what happens when an engineer asks the ADK agent to investigate either a log file/snippet or a live Kubernetes cluster.

```mermaid
sequenceDiagram
    autonumber
    participant U as Engineer
    participant Srv as agents-cli / FastAPI Server
    participant A as k8s_investigation_agent
    participant K as k8s_tools (kubectl)
    participant L as LogStore & ToolContext.state
    participant M as Gemini (gemini-3.8-flash)

    U->>Srv: Prompt (log path, pasted logs, or cluster request)
    Srv->>A: Forward user message
    A->>M: Send system instructions + 16 tool declarations

    alt File path or pasted logs
        M-->>A: Call load_logs_from_path or load_logs_from_text
        A->>L: Parse lines into LogEntry records and save in state
        L-->>A: Return summary (line count, time range, levels, pods)
    else Live cluster investigation
        M-->>A: Call list_k8s_contexts / get_cluster_pods / get_pod_details / get_k8s_events / get_nodes_info / get_service_endpoints / get_deployment_history
        A->>K: Run read-only kubectl commands
        K-->>A: Return pod states, exit codes, events, node conditions, endpoints, revisions
        M-->>A: Call fetch_pod_logs(pod_name, previous=True)
        A->>K: Run kubectl logs --timestamps
        K-->>A: Return raw container logs
        A->>L: Index fetched logs into session state
        L-->>A: Return summary
    end

    loop Evidence gathering & callback signal tracking
        M-->>A: Call detect_k8s_patterns / extract_timeline / search_logs / get_log_window
        A->>L: Rehydrate LogStore from state and run query
        L-->>A: Return matching line numbers, timestamps, and excerpts
        A-->>M: Return tool response (recording ConfidenceSignals via after_tool_callback)
    end

    M-->>A: Call format_incident_report(summary, root cause, evidence, timeline, next steps)
    A-->>M: Return boxed incident report + computed confidence score
    M-->>A: Output formatted_report verbatim
    A-->>Srv: Stream response & OTel spans
    Srv-->>U: Display investigation report
```

### Why `fetch_pod_logs` Feeds Back Into `LogStore`

When `fetch_pod_logs` pulls logs from a live pod, it writes them straight into `tool_context.state["k8s_log_records"]` instead of dumping hundreds of raw lines back into the model context. From that point on, the agent inspects live pod logs with the exact same `detect_k8s_patterns`, `extract_timeline`, `search_logs`, and `get_log_window` tools used for static log files.

---

## 3. Standalone CLI Investigation Flow (`k8s-investigate`)

The standalone CLI runs a two-stage loop in LLM mode to enforce `StructuredSynthesis`, or runs locally offline when `--offline` is set.

```mermaid
flowchart LR
    Input["Log Source (file, directory, or stdin)"] --> Store["LogStore (indexed LogEntry tuple)"]
    Store --> Check{"Empty log input?"}
    Check -->|Yes| Empty["Return low-severity empty InvestigationReport"]
    Check -->|No| Mode{"--offline flag?"}

    Mode -->|Yes| Offline1["Run summarize, detect_patterns, extract_timeline"]
    Offline1 --> Offline2["Inspect deduplicated get_window slices around top hits"]
    Offline2 --> Offline3["Map matched patterns via _PATTERN_PLAYBOOK"]
    Offline3 --> Report["InvestigationReport (Box, Markdown, or JSON)"]

    Mode -->|No| Creds{"Credentials present? (ADC / Vertex AI or API key)"}
    Creds -->|No| Err["Raise MissingCredentialsError"]
    Creds -->|Yes| Loop["Tool-calling loop (up to max_steps=8) + step_callback"]
    Loop --> Synth["Final generate_content with response_schema=StructuredSynthesis"]
    Synth --> Report
```

---

## 4. Evaluation Flow (`agents-cli eval`)

Regression quality is graded against `tests/eval/datasets/basic-dataset.json` using three custom LLM-as-judge metrics in `tests/eval/eval_config.yaml` (threshold `>= 3.5` on a `1` to `5` scale).

```mermaid
flowchart LR
    Dataset["tests/eval/datasets/basic-dataset.json (3 EvalCase items)"] --> Gen["agents-cli eval generate"]
    Gen --> Server["Local ADK Server (app/agent.py)"]
    Server --> Traces["artifacts/traces/traces_*.json"]
    Traces --> Grade["agents-cli eval grade"]
    Config["eval_config.yaml (root_cause, format_and_no_hallucination, tool_trajectory; judge: gemini-3.8-flash)"] --> Grade
    Grade --> Results["artifacts/grade_results/results_*.json & .html (threshold >= 3.5/5)"]
```

---

## 5. Multi-Target Production & Network Security Architecture

This repository supports all three `agents-cli` deployment targets side-by-side in `deployment/terraform/` (`agent_runtime/`, `cloud_run/`, and `gke/`) using one shared container image (`Dockerfile` + `app/fast_api_app.py`) pushed to Artifact Registry by Cloud Build.

```mermaid
flowchart TD
    Operator["Allowlisted Engineer IP (MY_IPV4/32, MY_IPV6/128)"]
    IAMClient["GCP IAM / Playground Principal (OAuth Bearer Token)"]

    subgraph GCP["Google Cloud Project (k8s-investigation-agent-517622, us-east1)"]
        subgraph Build["Container Build & Registry"]
            CloudBuild["Cloud Build (Dockerfile)"]
            GAR["Artifact Registry (k8s-investigator:latest)"]
            CloudBuild --> GAR
        end

        subgraph Target1["1. Vertex AI Agent Runtime (agent_runtime)"]
            ReEngine["Reasoning Engine (reasoningEngines/8474216490734714880)"]
            ReSessions["VertexAiSessionService & Memory Bank"]
            ReEngine --> ReSessions
        end

        subgraph Target2["2. Cloud Run + Custom VPC (cloud_run)"]
            CRIngress["HTTPS Service (k8s-investigator, allUsers + AllowedCidrsMiddleware)"]
            CRVPC["Direct VPC Egress (k8s-agent-prod-vpc -> k8s-agent-egress-subnet)"]
            CRNAT["Cloud Router + Cloud NAT (k8s-agent-nat)"]
            CRIngress --> CRVPC --> CRNAT
        end

        subgraph Target3["3. Private GKE Autopilot (gke)"]
            GKEFW["GCP L4 Firewall (loadBalancerSourceRanges allow + 0.0.0.0/0 deny)"]
            GKELB["External Network LoadBalancer (:8080, externalTrafficPolicy=Local)"]
            GKEPods["HPA Pods (2..10 replicas, AllowedCidrsMiddleware + PDB)"]
            GKEWI["Workload Identity (k8s-investigator-app GCP SA)"]
            GKENAT["Private VPC (k8s-investigator-network) + Cloud NAT"]
            GKEFW --> GKELB --> GKEPods --> GKEWI
            GKEPods --> GKENAT
        end

        subgraph Platform["Shared AI & Observability Backend"]
            Gemini["Vertex AI Gemini Platform (gemini-3.8-flash, global)"]
            OTel["Cloud Trace, Cloud Logging, Cloud Monitoring & GCS Completions"]
        end
    end

    IAMClient --> ReEngine
    Operator --> CRIngress
    Operator --> GKEFW

    GAR --> CRIngress
    GAR --> GKEPods

    ReEngine --> Gemini
    CRVPC --> Gemini
    GKEWI --> Gemini

    ReEngine --> OTel
    CRIngress --> OTel
    GKEPods --> OTel
```

### Public Endpoint IP Whitelisting Flow (L4 + L7 Defense-in-Depth)

```mermaid
flowchart LR
    Req["Incoming Request"] --> Target{"Deployment Target"}

    Target -->|GKE :8080| L4Check{"Client IP in loadBalancerSourceRanges?"}
    L4Check -->|No| DropL4["Dropped by GCP Firewall (0.0.0.0/0 deny)"]
    L4Check -->|Yes| LocalPol["externalTrafficPolicy=Local (preserves real client IP, no kube-proxy SNAT)"]
    LocalPol --> L7GKE{"Client IP in ALLOWED_CIDRS?"}
    L7GKE -->|No| Deny403A["403 Forbidden (AllowedCidrsMiddleware)"]
    L7GKE -->|Yes| FastAPIApp["FastAPI Handler (/dev-ui/, /run_sse, /a2a/app/)"]

    Target -->|Cloud Run HTTPS| XFF["Cloud Run sets X-Forwarded-For (IPv4 or IPv6)"]
    XFF --> L7CR{"First hop IP in ALLOWED_CIDRS?"}
    L7CR -->|No| Deny403B["403 Forbidden (AllowedCidrsMiddleware)"]
    L7CR -->|Yes| FastAPIApp

    Target -->|Agent Runtime| IAMCheck{"Valid GCP IAM Bearer Token?"}
    IAMCheck -->|No| Deny401["401 / 403 Denied by Vertex AI API"]
    IAMCheck -->|Yes| REApp["ReasoningEngineApp (:streamQuery / Playground)"]
```

- See [deployment/terraform/](../deployment/terraform/) (`agent_runtime/`, `cloud_run/`, `gke/`) and [README.md](../README.md#production-deployment-targets-agent_runtime-vs-cloud_run-vs-gke) for the multi-target Terraform layout.
- See [troubleshooting/public-endpoint-ip-whitelisting.md](../troubleshooting/public-endpoint-ip-whitelisting.md) for setting `load_balancer_source_ranges`, `ALLOWED_CIDRS`, and gitignored `local.auto.tfvars` without exposing personal IPs in version control.

---

## 6. Target Production Architecture (4-Pillar Roadmap)

Pillars 1 through 4 are complete across local tools, evaluation harness, multi-target Google Cloud deployments (`agent_runtime`, `cloud_run`, `gke`) with IP allowlisting, in-cluster GKE MCP access, Vertex AI Memory Bank, zero-trust SPIFFE Agent Identity (`--agent-identity` -> `Impersonate-User`), Agent Gateway tool governance (`AGENT_TO_ANYWHERE` + `AuthzPolicy`), OpenTelemetry observability (**Cloud Trace**, **Cloud Logging**, `gs://prompts_store_agent`, **Cloud Monitoring** budget alerts), and formal governance ([governance/agent-governance.md](governance/agent-governance.md)).

```mermaid
flowchart TD
    P1["Pillar 1: BUILD (Done) -> ADK root_agent, LogStore & 8 read-only kubectl tools, boxed output, agents-cli eval"]
    P2["Pillar 2: DEPLOY & SCALE (Done) -> Agent Runtime, Cloud Run, GKE Autopilot, OTel, IP Allowlist, GKE MCP & Memory Bank"]
    P3["Pillar 3: GOVERN (Done) -> SPIFFE Agent Identity & K8s Impersonation + Agent Gateway & AuthzPolicy Tool Governance"]
    P4["Pillar 4: OPTIMIZE (Done) -> Cloud Trace, Cloud Logging + GCS Prompt Store, Cloud Monitoring Budget Alerts, agent-governance.md"]

    P1 --> P2 --> P3 --> P4
```

- See [troubleshooting/mcp-gke-remote-access.md](../troubleshooting/mcp-gke-remote-access.md) for the GKE `k8s-mcp-server` setup.
- See [troubleshooting/memory-bank-agent-runtime.md](../troubleshooting/memory-bank-agent-runtime.md) for cross-session Vertex AI Memory Bank setup.
- See [troubleshooting/spiffe-agent-identity.md](../troubleshooting/spiffe-agent-identity.md) for `--agent-identity`, OIDC token verification, GKE `Impersonate-User`, and `data_access` audit log verification.
- See [troubleshooting/agent-gateway-governance.md](../troubleshooting/agent-gateway-governance.md) for `k8s-investigator-gateway` (`AGENT_TO_ANYWHERE`), `AuthzPolicy` allow/deny enforcement, and Gateway CA trust setup.
- See [troubleshooting/observability-and-governance.md](../troubleshooting/observability-and-governance.md) and [docs/governance/agent-governance.md](governance/agent-governance.md) for Cloud Trace, Cloud Logging + GCS prompt archive, Cloud Monitoring budget alerts, and governance controls.
