# Next Phase Plan: Observability, Cost Optimization & Agent Governance (Pillar 4: OPTIMIZE)

With **Pillar 1 (BUILD)**, **Pillar 2 (DEPLOY & SCALE + MCP + Memory Bank)**, and **Pillar 3 (GOVERN: SPIFFE Agent Identity + Agent Gateway Allow/Deny Policies)** complete and running in production, the final milestone (**Pillar 4: OPTIMIZE**) equips `k8s-investigator` with end-to-end **OpenTelemetry observability** (**Cloud Trace**, **Cloud Logging**, **Cloud Monitoring**), **token/latency cost budget alerting**, and a formal **Agent Governance specification** (`docs/governance/agent-governance.md`).

---

## 1. Why Observability & Governance Matter in Production

Running an AI agent in production has the same operational requirements as running any production microservice, with two extra dimensions: **non-deterministic tool/model execution** and **token-driven cost**:

- **Traces (Cloud Trace)**: Show the end-to-end story of a single investigation. Each user query produces a root trace where every ADK workflow step, Gemini model call, and MCP tool invocation (routed through Agent Gateway) appears as a timed span, answering *what ran, in what order, and where time went*.
- **Logs (Cloud Logging)**: Show the exact content and verdicts of each step. Combining **Agent Runtime logs** (including optional prompt input and response output capture), **Agent Gateway logs** (`networkservices.googleapis.com/gateway_requests` with `ALLOWED`/`DENIED` decisions), and **GKE Data Access Audit Logs** (`Impersonate-User` SPIFFE attribution) gives full auditability from user prompt to Kubernetes API call.
- **Metrics & Budgets (Cloud Monitoring)**: Track aggregate performance and cost over time: **tokens per investigation**, **tool calls per investigation**, and **seconds per investigation**, backed by automated alert policies before anomalous loops or runaway prompts spike spend.
- **Agent Governance (`docs/governance/agent-governance.md`)**: Codifies ownership, escalation, Gateway least-privilege rules, Memory Bank allow/deny boundaries and retention, change approval gates, evaluation quality thresholds, and telemetry access control in one reviewable document.

---

## 2. Current Telemetry Baseline vs. Target State

Inspecting [app/fast_api_app.py](../app/fast_api_app.py) and live Agent Runtime `projects/791057061769/locations/us-east1/reasoningEngines/8474216490734714880` shows what is already active vs. what this phase enables:

| Capability | Current State (Live) | Target State (Pillar 4) |
| :--- | :--- | :--- |
| **Container OTel Export** | `otel_to_cloud = True` and `OTEL_TRACES_SAMPLER = always_on` in [app/fast_api_app.py](../app/fast_api_app.py) | Keep ADK auto-instrumentation + always-on trace sampling |
| **Agent Engine Telemetry** | `GOOGLE_CLOUD_AGENT_ENGINE_ENABLE_TELEMETRY=true` | Keep enabled on Agent Runtime revisions |
| **Prompt & Response Content Capture** | `OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT=NO_CONTENT`, `ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS=false` | Enable prompt/response capture for debugging & trace inspection (with GCS archive option) |
| **GCS Telemetry / Prompt Bucket** | `telemetryConfig: null` | Optional dedicated GCS bucket (e.g., `k8s-agent-prompts-store`) for large prompt/response retention |
| **Custom Investigation Metrics & Alerts** | Built-in ADK/Agent Engine spans only; no cost/latency budget alert policy | Custom OpenTelemetry metrics (tokens, tool calls, duration per investigation) + Cloud Monitoring `p99` budget alert policy |
| **Formal Governance Spec** | Operational policies spread across Terraform/runbooks | Single approved governance document at `docs/governance/agent-governance.md` |

---

## 3. Target Observability & Governance Architecture

![OpenTelemetry Observability and Governance Architecture](images/08-observability-governance-architecture.jpg)

```mermaid
flowchart LR
    User["Operator / SRE\n(Playground / :streamQuery)"] --> AR

    subgraph AR["Vertex AI Agent Runtime (k8s-investigator)"]
        ADK["Google ADK Runtime\n(OTel Auto-Instrumentation +\nCustom Investigation Metrics)"]
        Env["Telemetry Config\n(ENABLE_TELEMETRY=true,\nCapture Message Content)"]
    end

    subgraph Obs["Google Cloud Observability (Pillar 4)"]
        Trace["Cloud Trace\n(Root Trace + LLM & Tool Spans)"]
        Logs["Cloud Logging\n(Runtime Logs + Prompt/Response +\nGateway Logs + GKE Audit Logs)"]
        GCS["Cloud Storage Bucket\n(Optional Prompt/Response Archive)"]
        Mon["Cloud Monitoring\n(Tokens, Tool Calls, Latency Histograms\n-> p99 Budget Alert Policy)"]
    end

    subgraph Gov["Runtime Enforcement & Compliance"]
        GW["Agent Gateway\n(ALLOWED / DENIED AuthzPolicy)"]
        GKE["GKE k8s-mcp-server\n(SPIFFE Impersonate-User)"]
        Doc["docs/governance/agent-governance.md\n(Ownership, RBAC, Memory, Evals, Telemetry)"]
    end

    ADK -->|"OTLP Spans"| Trace
    ADK -->|"Structured Logs"| Logs
    Env -.->|"Large Payloads"| GCS
    ADK -->|"OTel Metrics"| Mon
    ADK -->|"Egress MCP + SPIFFE ID"| GW --> GKE
    GW -->|"gateway_requests"| Logs
    GKE -->|"cloudaudit/data_access"| Logs
    Doc -.->|"Governs"| AR
```

---

## 4. Step-by-Step Implementation Plan

### Step 1: Enable Prompt/Response Telemetry Capture & Optional GCS Storage

Without modifying core investigation logic (relying on ADK + OpenTelemetry built-in instrumentation):

1. Update Agent Runtime environment configuration so telemetry logs both span metadata and GenAI prompt/response payloads (`OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT` and `ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS`), preserving `--agent-identity`, `--agent-gateway-egress`, `K8S_MCP_URL`, `MCP_AUTH_MODE=spiffe`, and `--secrets MCP_AUTH_TOKEN=k8s-mcp-auth-token:latest`.
2. Verify in **Google Cloud Console -> Gemini Platform -> Agents -> Deployments -> `k8s-investigator`** that both **OpenTelemetry traces/logs/metrics** and **logging of prompt input and response output** are enabled.
3. Optionally create and attach a dedicated GCS bucket (for example `gs://k8s-agent-prompts-store-517622` in multi-region `us`) for long-lived or oversized prompt/response payloads.

### Step 2: Run Live Investigation & Verify Cloud Trace + Cloud Logging

1. Trigger a fresh investigation against the faulty GKE workload:
   `"Investigate issue with nginx pod in the default namespace"` (or target `nginx-777d77594-skscq`).
2. **Cloud Trace / Agent Platform -> Traces**:
   - Confirm each request creates a trace ID with sequential child spans for each `call_llm` (Gemini), `execute_tool` (MCP tool via `k8s-investigator-gateway`), and `format_incident_report`.
   - Inspect Graph View and Timeline View to measure per-step latency (`ms`/`s`) and verify captured input/output attributes.
3. **Cloud Logging (Logs Explorer)**:
   - Query Agent Runtime logs:
     ```text
     resource.type="aiplatform.googleapis.com/ReasoningEngine"
     resource.labels.reasoning_engine_id="8474216490734714880"
     ```
   - Cross-correlate one incident across all three log planes:
     1. Agent Runtime execution & GenAI prompt/response logs
     2. Agent Gateway policy verdict logs (`networkservices.googleapis.com/gateway_requests`)
     3. GKE Kubernetes API audit logs (`cloudaudit.googleapis.com/data_access`) attributed to the SPIFFE ID.

### Step 3: Record Custom Investigation Metrics & Configure Cost/Latency Budget Alerts

1. Export OpenTelemetry histogram/counter metrics at the completion of each investigation (wired cleanly without changing investigation behavior):
   - **Tokens per investigation** (prompt + completion token count)
   - **Tool calls per investigation** (count of ADK/MCP tool invocations)
   - **Duration per investigation** (end-to-end investigation seconds)
2. Provision a **Cloud Monitoring Alert Policy** (for example via `gcloud monitoring policies create` or Terraform under `deployment/terraform/agent_runtime/`) named `k8s-investigator-budget-exceeded`:
   - **Condition 1 (Latency Budget)**: triggers when 99th-percentile (`p99`) investigation duration exceeds **120 seconds**.
   - **Condition 2 (Token / Cost Budget)**: triggers when 99th-percentile (`p99`) token usage exceeds **50,000 tokens**.
   - **Combiner**: `OR` (alerts if either threshold breaches), ready to bind to email, Slack, or PagerDuty notification channels.
3. Verify metrics appear in **Metrics Explorer** and the alert policy renders under **Monitoring -> Alerting**.

### Step 4: Author Formal Governance Specification (`docs/governance/agent-governance.md`)

Create `docs/governance/agent-governance.md` as the single compliance and operational contract for `k8s-investigator`, covering:

1. **Document Control & Executive Summary**: Version, effective date, enforcement status, and scope (`agent_runtime`, `cloud_run`, `gke`, `k8s-mcp-server`).
2. **Ownership & Escalation Matrix**: Agent owner team, platform/security reviewers, and on-call escalation path.
3. **Identity & Agent Gateway Permissions (Least Privilege)**:
   - Workload Identity: `--agent-identity` (`spiffe://agents.global.org-626569433391.system.id.goog/resources/aiplatform/projects/791057061769/locations/us-east1/reasoningEngines/8474216490734714880`) + GKE `ClusterRole/k8s-mcp-readonly` impersonation.
   - Egress Governance: `k8s-investigator-gateway` (`AGENT_TO_ANYWHERE`) with explicit **Allow** (10 read-only MCP tools + `.googleapis.com`) and explicit **Deny** (`restart_deployment`, `get_secret`).
4. **Memory Bank Governance & Data Retention**:
   - **Allowed Memory Topics**: Kubernetes incident root causes, recurring pod/workload failure signatures, non-sensitive cluster topology notes, and user formatting preferences.
   - **Prohibited from Memory**: Passwords, Kubernetes Secret values, OIDC/Bearer tokens, API keys, PII, raw unredacted log dumps, and unverified speculation.
   - **Retention & Scoping**: User-scoped memory isolation and retention controls.
5. **Change Management & Review Approvals**: Required PR reviewers across agent code (`src/`, `app/`), security/gateway Terraform (`deployment/terraform/`), evaluation datasets (`tests/eval/`), and cluster RBAC manifests.
6. **Evaluation & Quality Gate Criteria**: References [tests/eval/eval_config.yaml](../tests/eval/eval_config.yaml) (`k8s_root_cause_and_evidence`, `k8s_format_and_no_hallucination`, `k8s_tool_trajectory_and_grounding`, minimum threshold `>= 3.5` on 1-to-5 `gemini-3.8-flash` LLM-as-judge grading, plus `uv run pytest` pass requirements before deployment).
7. **Telemetry & Data Access Governance**: Who can view Cloud Trace spans, captured prompts/responses, GCS prompt archives, Cloud Logging audit streams, and Cloud Monitoring budgets, plus redaction/secret-hygiene rules.

### Step 5: Final Verification & Complete 4-Pillar Project Recap

1. Run unit/integration tests (`uv run pytest tests/unit tests/integration tests/test_adk_agent.py tests/test_log_tools.py -v`) and `agents-cli eval run --config tests/eval/eval_config.yaml --region global --qps 2`.
2. Add an observability and governance runbook under `troubleshooting/`, update [README.md](../README.md) (checking off Pillar 4: `OPTIMIZE`), [docs/architecture.md](../docs/architecture.md), and [docs/prompts.md](../docs/prompts.md).

---

## 5. End-to-End 4-Pillar Journey Summary (Series Recap)

| Pillar | Chapters | Core Capabilities Delivered in This Repository |
| :--- | :--- | :--- |
| **Pillar 1: BUILD** | Chapters 1 to 4 | Migrated from a basic loop to Google ADK (`app/agent.py`), indexed `LogStore` & read-only K8s tools, deterministic evidence-weighted confidence + boxed incident report output, and automated LLM-as-judge evaluation (`tests/eval/eval_config.yaml`). |
| **Pillar 2: DEPLOY & SCALE** | Chapters 5 to 6 | Multi-target production deployments across **Agent Runtime**, **Cloud Run**, and **GKE Autopilot** with IP allowlisting (`AllowedCidrsMiddleware` + L4/L7 restrictions), in-cluster remote **GKE MCP Server** (`k8s-mcp-server`), and cross-session **Vertex AI Memory Bank**. |
| **Pillar 3: GOVERN** | Chapters 7 to 8 | Zero-trust cryptographic **SPIFFE Agent Identity** (`--agent-identity` -> STS OIDC verification -> Kubernetes `Impersonate-User` read-only RBAC) plus **Agent Gateway** (`k8s-investigator-gateway`, `AGENT_TO_ANYWHERE`) with `AuthzPolicy` allow/deny rules blocking `restart_deployment` and `get_secret`. |
| **Pillar 4: OPTIMIZE** *(This Plan)* | Chapters 9 to 10 | **Cloud Trace**, **Cloud Logging** (prompt/response capture + optional GCS bucket), **Cloud Monitoring** (tokens/tool-calls/duration histograms + `p99` budget alert policy), and formal compliance spec in `docs/governance/agent-governance.md`. |
