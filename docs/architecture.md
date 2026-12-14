# Architecture and Application Flow

This document describes how `k8s-investigator` is put together today (Pillar 1: Build) and how the pieces fit into the longer-term production plan on Google Cloud.

## Why the Project Is Built This Way

When you troubleshoot a broken Kubernetes pod, logs can easily grow to thousands of lines, and half of what matters sits inside timestamps, exit codes, and surrounding context rather than a single error message. Dumping an entire log file into one big prompt wastes tokens and makes it easy for a model to guess line numbers or mix up symptoms with root causes.

To avoid that, `k8s-investigator` keeps the raw logs inside an indexed in-memory store (`LogStore`) and gives the model a small set of inspection tools instead. Both the ADK agent (`agents-cli`) and the standalone CLI (`k8s-investigate`) share that same log indexing, pattern catalog, and read-only `kubectl` layer, so behavior stays consistent whichever way you run it.

## 1. High-Level System Architecture

```mermaid
flowchart TD
    User["Engineer / Operator"]

    subgraph Entrypoints["Entrypoints"]
        AgentsCLI["agents-cli (run / playground / eval)"]
        StandaloneCLI["k8s-investigate CLI (files / stdin / --offline)"]
        PythonAPI["Python API (K8sInvestigationAgent)"]
    end

    subgraph Agents["Agent Layer"]
        ADKAgent["ADK LlmAgent (app/agent.py -> k8s_investigation_agent)"]
        GenAILoop["K8sInvestigationAgent LLM Loop (agent.py)"]
        OfflineEngine["Deterministic Offline Analyzer (_investigate_offline)"]
    end

    subgraph Tools["Investigation & Cluster Tools"]
        SessionState["ADK ToolContext.state (k8s_log_records)"]
        LogTools["LogStore Tools (log_tools.py)"]
        K8sTools["Read-Only kubectl Tools (k8s_tools.py)"]
    end

    subgraph External["External Dependencies"]
        VertexAI["Vertex AI / AI Studio (gemini-3.8-flash via ADC or API key)"]
        K8sCluster["Kubernetes Cluster (kubectl get / logs / events)"]
    end

    User --> AgentsCLI
    User --> StandaloneCLI
    User --> PythonAPI

    AgentsCLI --> ADKAgent
    StandaloneCLI --> GenAILoop
    StandaloneCLI --> OfflineEngine
    PythonAPI --> GenAILoop
    PythonAPI --> OfflineEngine

    ADKAgent --> SessionState
    ADKAgent --> LogTools
    ADKAgent --> K8sTools

    GenAILoop --> LogTools
    OfflineEngine --> LogTools

    ADKAgent --> VertexAI
    GenAILoop --> VertexAI
    K8sTools --> K8sCluster
```

### Main Components

- **ADK Entrypoint (`app/agent.py` and `src/k8s_investigator/adk_agent.py`)**: Exports `root_agent` (`k8s_investigation_agent`) so `agents-cli run`, `agents-cli playground`, and `agents-cli eval` can discover and run the agent directly. Log lines loaded during a chat session are serialized as JSON records in `tool_context.state["k8s_log_records"]` so multi-turn sessions stay serializable.
- **Standalone Runner (`src/k8s_investigator/agent.py` and `src/k8s_investigator/cli.py`)**: Provides `k8s-investigate` for quick terminal use. It supports files, directories, piped `stdin`, JSON or Markdown output, and an `--offline` mode that runs without calling any LLM.
- **Log Store (`src/k8s_investigator/log_tools.py`)**: Parses plain-text logs, `[pod/container]` prefixes, `klog` timestamps, and JSON log lines into `LogEntry` records with 1-based line numbers. Exposes five inspection functions: `summarize_logs`, `detect_k8s_patterns`, `search_logs`, `get_log_window`, and `extract_timeline`.
- **Read-Only Cluster Tools (`src/k8s_investigator/k8s_tools.py`)**: Wraps read-only `kubectl` commands (`config get-contexts`, `get pods`, `get pod`, `get events`, `get nodes`, and `logs --timestamps`) with a 15-second timeout and structured JSON parsing. No mutating operations are exposed.
- **Typed Report Models (`src/k8s_investigator/models.py`)**: Defines Pydantic schemas (`EvidenceItem`, `TimelineEvent`, `Finding`, `StructuredSynthesis`, `InvestigationStep`, `InvestigationReport`) and `render_markdown()` so every finding carries explicit `source:line_number` references and verbatim log excerpts.

## 2. Application Flow (ADK and `agents-cli`)

The diagram below traces what happens when an engineer asks the ADK agent to investigate either a log file or a live Kubernetes cluster.

```mermaid
sequenceDiagram
    autonumber
    participant U as Engineer
    participant CLI as agents-cli / ADK Server
    participant A as k8s_investigation_agent
    participant K as k8s_tools (kubectl)
    participant L as LogStore & ToolContext.state
    participant M as Gemini (gemini-3.8-flash)

    U->>CLI: Prompt (log path, pasted logs, or pod/cluster request)
    CLI->>A: Forward user message
    A->>M: Send system instructions + 13 tool declarations

    alt File path or pasted logs
        M-->>A: Call load_logs_from_path or load_logs_from_text
        A->>L: Parse lines into LogEntry records and save in state
        L-->>A: Return summary (line count, time range, levels, pods)
    else Live cluster investigation
        M-->>A: Call list_k8s_contexts / get_cluster_pods / get_pod_details / get_k8s_events
        A->>K: Run read-only kubectl commands
        K-->>A: Return pod states, exit codes, events, node conditions
        M-->>A: Call fetch_pod_logs(pod_name, previous=True)
        A->>K: Run kubectl logs --timestamps
        K-->>A: Return raw container logs
        A->>L: Index fetched logs into session state
        L-->>A: Return summary
    end

    loop Evidence gathering
        M-->>A: Call detect_k8s_patterns / extract_timeline / search_logs / get_log_window
        A->>L: Rehydrate LogStore from state and run query
        L-->>A: Return matching line numbers, timestamps, and excerpts
        A-->>M: Return tool response
    end

    M-->>A: Final Markdown report (root cause, timeline, verbatim evidence, next steps)
    A-->>CLI: Stream response
    CLI-->>U: Display investigation report
```

### Why `fetch_pod_logs` Feeds Back Into `LogStore`

When `fetch_pod_logs` pulls logs from a live pod, it writes them straight into `tool_context.state["k8s_log_records"]` instead of dumping hundreds of raw lines back into the model context. From that point on, the agent inspects live pod logs with the exact same `detect_k8s_patterns`, `extract_timeline`, `search_logs`, and `get_log_window` tools used for static log files.

## 3. Standalone CLI Investigation Flow (`k8s-investigate`)

The standalone CLI follows a slightly different two-stage path in LLM mode so the final output is guaranteed to match the `InvestigationReport` schema, and it also provides an offline fallback when no API access is desired.

```mermaid
flowchart LR
    Input["Log Source (file, directory, or stdin)"] --> Store["LogStore (indexed LogEntry tuple)"]
    Store --> Check{"Empty log input?"}
    Check -->|Yes| Empty["Return low-severity empty InvestigationReport"]
    Check -->|No| Mode{"--offline flag?"}

    Mode -->|Yes| Offline1["Run summarize, detect_patterns, extract_timeline"]
    Offline1 --> Offline2["Inspect deduplicated get_window slices around top hits"]
    Offline2 --> Offline3["Map matched patterns via _PATTERN_PLAYBOOK"]
    Offline3 --> Report["InvestigationReport (Markdown or JSON)"]

    Mode -->|No| Creds{"Credentials present? (API key or Vertex AI env)"}
    Creds -->|No| Err["Raise MissingCredentialsError"]
    Creds -->|Yes| Loop["Tool-calling loop (up to max_steps=8) + step_callback"]
    Loop --> Synth["Final generate_content with response_schema=StructuredSynthesis"]
    Synth --> Report
```

### Offline vs. LLM Investigation

- **LLM mode** (`K8sInvestigationAgent._investigate_with_llm`): Runs up to `max_steps` (default `8`) manual tool-calling turns with `automatic_function_calling` disabled so every tool invocation can be recorded as an `InvestigationStep` and printed with `--verbose`. After the tool loop finishes, a final `generate_content` call enforces `response_schema=StructuredSynthesis`.
- **Offline mode** (`K8sInvestigationAgent._investigate_offline`): Runs `summarize_logs`, `detect_k8s_patterns`, `extract_timeline`, and deduplicated `get_log_window` lookups locally, mapping matches against 12 known Kubernetes failure signatures in `K8S_PATTERNS` (`oom_killed`, `crash_loop_backoff`, `image_pull_failure`, `container_config_error`, `probe_failure`, `pod_eviction_or_pressure`, `scheduling_failure`, `network_dns_failure`, `rbac_auth_failure`, `tls_cert_error`, `volume_mount_failure`, and `runtime_panic_or_exception`). If none of those match, it falls back to error-level entries so unexpected application errors still surface with line numbers.

## 4. Evaluation Flow (`agents-cli eval`)

Regression quality is checked with the evaluation dataset in `tests/eval/datasets/basic-dataset.json` and the judge configuration in `tests/eval/eval_config.yaml`.

```mermaid
flowchart LR
    Dataset["tests/eval/datasets/basic-dataset.json (3 EvalCase items)"] --> Gen["agents-cli eval generate"]
    Gen --> Server["Local ADK Server (app/agent.py)"]
    Server --> Traces["artifacts/traces/traces_*.json"]
    Traces --> Grade["agents-cli eval grade"]
    Config["tests/eval/eval_config.yaml (k8s_root_cause_and_evidence, judge: gemini-3.8-flash)"] --> Grade
    Grade --> Results["artifacts/grade_results/results_*.json & .html (threshold >= 3.5/5)"]
```

## 5. Target Production Architecture (4-Pillar Roadmap)

Pillar 1 establishes the local tools, ADK runtime contract, and evaluation loop. Pillars 2 through 4 layer deployment, zero-trust governance, and cloud observability on top without rewriting the core investigation logic.

```mermaid
flowchart TD
    P1["Pillar 1: BUILD (Current) -> ADK root_agent, LogStore & read-only kubectl tools, agents-cli eval"]
    P2["Pillar 2: DEPLOY & SCALE -> Agent Runtime / Cloud Run / GKE, MCP cluster access, Memory Bank"]
    P3["Pillar 3: GOVERN -> SPIFFE Agent Identity (no static keys), Agent Gateway tool allow/deny policies"]
    P4["Pillar 4: OPTIMIZE -> Cloud Trace / Logging / Monitoring, BigQuery analytics, token & duration budgets"]

    P1 --> P2 --> P3 --> P4
```
