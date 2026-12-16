# Agent Governance Specification: `k8s-investigator`

- **Document Version**: `1.0`
- **Effective Date**: `2026-12-16`
- **Status**: `Approved & Enforced`
- **Agent Name / Resource**: `k8s-investigator` (`k8s_investigation_agent`, model `gemini-3.8-flash`)
- **Primary Production Runtime**: `projects/791057061769/locations/us-east1/reasoningEngines/8474216490734714880`
- **Repository**: `https://github.com/amritbh/k8s-troubleshooting-agent`

---

## 1. Executive Summary

`k8s-investigator` is a **read-only Kubernetes incident investigation and root-cause analysis agent** running on Google Cloud Gemini Platform (Vertex AI Agent Runtime), with companion Cloud Run and GKE Autopilot deployment targets. Governance for this agent enforces defense-in-depth across six control planes:

1. **Clear Ownership & Escalation**: Named technical owners for code, cloud infrastructure, security policies, and alert triage.
2. **Cryptographic Identity & Gateway Least Privilege**: Platform-issued SPIFFE workload identity combined with Layer 7 **Agent Gateway (`AGENT_TO_ANYWHERE`)** allow/deny `AuthzPolicy` enforcement and Kubernetes read-only `Impersonate-User` RBAC.
3. **Bounded Memory Bank Persistence**: Structured cross-session recall limited to non-sensitive Kubernetes troubleshooting findings, explicitly excluding secrets, tokens, and PII.
4. **Controlled Change Management**: Branch/PR review gates, Terraform diff approval before `--apply`, and separation of production vs. temporary demo flags.
5. **Measurable Quality Gates**: Mandatory `pytest` verification and automated `agents-cli eval run` LLM-as-judge grading before any deployment.
6. **Least-Privilege Telemetry Access**: OpenTelemetry trace, log, GCS prompt archive, and Cloud Monitoring metric collection with role-scoped access and cost/latency budget alerting.

---

## 2. Agent Ownership & Escalation Matrix

| Role | Owner / Group | Responsibilities |
| :--- | :--- | :--- |
| **Agent & Repository Owner** | Platform / SRE Owner (`amritbh`) | Overall accountability for `k8s-investigator` capabilities, releases, instructions (`ADK_INSTRUCTION`), and roadmap. |
| **Runtime & Infrastructure Owner** | Cloud Platform / DevOps Engineering | Manages GCP project `k8s-investigation-agent-517622` (`us-east1`), Agent Runtime, Cloud Run, GKE Autopilot (`k8s-agent-cluster`), and Terraform state. |
| **Security & Gateway Policy Owner** | Platform Security / IAM Lead | Owns `--agent-identity` SPIFFE bindings, `AuthzPolicy` rules on `k8s-investigator-gateway`, `AllowedCidrsMiddleware`, IP whitelisting, and `ClusterRole/k8s-mcp-readonly`. |
| **Evaluation & Quality Gate Owner** | SRE / QA Engineering | Maintains [tests/eval/datasets/](../../tests/eval/datasets/) and [tests/eval/eval_config.yaml](../../tests/eval/eval_config.yaml) grading criteria and regression sign-off. |
| **On-Call / Budget Triage** | Platform / SRE Team | Responds to Cloud Monitoring alerts (`alertPolicies/12485210933899015923`) when investigation p99 latency exceeds `120s` or token usage exceeds `50,000` tokens. |

### Escalation Path

1. **Tier 1 (Agent / Tool Errors or Budget Alert)**: Inspect **Cloud Logging** (`reasoning_engine_stdout`, `gateway_requests`) and **Cloud Trace** for slow or failing spans.
2. **Tier 2 (Identity / MCP / GKE Connectivity)**: Verify SPIFFE OIDC verification on `k8s-mcp-server`, `ClusterRoleBinding/k8s-mcp-readonly`, and GKE `data_access` audit logs.
3. **Tier 3 (Policy Breach or Cost Spike)**: Disable temporary demo env vars (`MCP_ENABLE_GOVERNED_DEMO_TOOLS-`), verify `DENY` policies on `k8s-investigator-gateway`, or scale down standby GKE workloads.

---

## 3. Agent Identity, Gateway Permissions & Least-Privilege Boundaries

### 3.1 Workload Identity (`SPIFFE`) & Cluster Impersonation

- **Agent Runtime Identity**: `--agent-identity` (`identityType: AGENT_IDENTITY`)
  - **SPIFFE ID**: `spiffe://agents.global.org-626569433391.system.id.goog/resources/aiplatform/projects/791057061769/locations/us-east1/reasoningEngines/8474216490734714880`
- **MCP Authentication (`k8s_mcp_server`)**: Every outbound MCP request carries a Google STS OIDC token and `X-SPIFFE-ID` header ([src/k8s_investigator/agent_identity.py](../../src/k8s_investigator/agent_identity.py)), cryptographically verified by `k8s-mcp-server` ([k8s_mcp_server/auth.py](../../k8s_mcp_server/auth.py)) and forwarded to the Kubernetes API server via `Impersonate-User`.
- **GKE RBAC Ceiling**: The agent's SPIFFE ID is bound solely to `ClusterRole/k8s-mcp-readonly` (`get`, `list`, `watch` on `pods`, `pods/log`, `pods/status`, `events`, `nodes`, `namespaces`, `services`, `endpoints`, `deployments`, `replicasets`, `statefulsets`, `daemonsets`, `endpointslices`), with **zero write verbs** and **zero `secrets` permissions**.

### 3.2 Agent Gateway Policy Enforcement (`k8s-investigator-gateway`)

All Agent Runtime egress routes through **`projects/791057061769/locations/us-east1/agentGateways/k8s-investigator-gateway`** (`governedAccessPath: AGENT_TO_ANYWHERE`, protocol `MCP`), governed by [deployment/terraform/agent_runtime/agent_gateway_policy.tf](../../deployment/terraform/agent_runtime/agent_gateway_policy.tf) and [variables.tf](../../deployment/terraform/agent_runtime/variables.tf):

| Policy Resource | Evaluation Order | Action | Matched Traffic | Behavior |
| :--- | :---: | :---: | :--- | :--- |
| **`k8s-investigator-deny-mutations-secrets`** | **1 (Highest)** | **`DENY`** | `tools/call` for `restart_deployment` and `get_secret` | Immediately rejected with `HTTP 403 Forbidden` at the Gateway; never reaches `k8s-mcp-server` or GKE. |
| **`k8s-investigator-allow-readonly-tools`** | **2** | **`ALLOW`** | Base MCP methods (`MATCH_BASE_PROTOCOL_METHODS`), `tools/list`, and `tools/call` for `10` approved read-only tools: `get_cluster_pods`, `get_pod_details`, `fetch_pod_logs`, `get_k8s_events`, `get_nodes_info`, `list_pods`, `get_pod_logs`, `get_pod_events`, `get_deployment_history`, `investigate_kubernetes_logs` | Forwarded to `k8s-mcp-server` (`200 OK`) for SPIFFE OIDC verification & GKE execution. |
| **`k8s-investigator-allow-readonly-tools` (Google APIs rule)** | **2** | **`ALLOW`** | Outbound hosts containing `.googleapis.com` (including `:443` gRPC `:authority`) | Permits Vertex AI inference, Memory Bank, OTel Telemetry, Secret Manager, and GCS prompt uploads. |
| *(Implicit Catch-All)* | **3 (Lowest)** | **`DENY`** | Any unlisted external host or unapproved MCP tool | Blocked by default. |

### 3.3 Network & Endpoint Restrictions

- Public HTTP surfaces (Cloud Run / GKE LoadBalancers) enforce IP allowlisting via `AllowedCidrsMiddleware` ([app/app_utils/network.py](../../app/app_utils/network.py)) and LoadBalancer `loadBalancerSourceRanges` ([troubleshooting/public-endpoint-ip-whitelisting.md](../../troubleshooting/public-endpoint-ip-whitelisting.md)).
- The optional high-risk demo toggle `MCP_ENABLE_GOVERNED_DEMO_TOOLS=true` on `deployment/k8s-mcp-server` exists strictly for proving Gateway `403 DENIED` blocking and must be unset (`MCP_ENABLE_GOVERNED_DEMO_TOOLS-`) outside active demonstrations.

---

## 4. Memory Bank Policy: What the Agent Can and Cannot Remember

Cross-session persistence uses **Vertex AI Memory Bank** (`VertexAiMemoryBankService`) wired in [app/app_utils/services.py](../../app/app_utils/services.py) and invoked via `PreloadMemoryTool`, `load_memory_tool`, and `save_investigation_to_memory` (`after_agent_callback` + direct memory persistence under topic `k8s_incident_findings` in [src/k8s_investigator/adk_agent.py](../../src/k8s_investigator/adk_agent.py)).

### 4.1 What the Agent CAN Remember

Scoped per `(app_name, user_id)` under `reasoningEngines/8474216490734714880`:

- **Kubernetes Incident Root Causes & Signatures**: Distilled findings such as `ImagePullBackOff`, `OOMKilled` (Exit Code 137), `CrashLoopBackOff`, invalid image tags (`nginx123:abc`), failing readiness probes, or Service/Endpoints selector mismatches.
- **Affected Workload Metadata**: Namespace, Deployment/Pod/Service names, container names, and resource limit values observed during verified tool runs.
- **Validated Remediation Guidance & User Preferences**: Verified remediation steps (e.g., target image fixes or memory limit increases) and formatting preferences expressed by the user.

### 4.2 What the Agent CANNOT Remember

The agent, operators, and Memory Bank retention practices explicitly prohibit persisting:

- **Secrets & Credentials**: Kubernetes `Secret` contents, database passwords, API keys, Stripe keys, client secrets, `MCP_AUTH_TOKEN`, or OIDC/SPIFFE bearer tokens (`get_secret` is blocked at both Agent Gateway and GKE RBAC).
- **Personally Identifiable Information (PII)**: End-user personal data, email addresses, customer account records, or regulated healthcare/payment payloads.
- **Raw Unredacted Log Floods**: Multi-megabyte raw container logs must remain indexed in transient session state (`LogStore`) or short-lived GCS archives rather than long-term semantic memory.
- **Speculative or Unverified Claims**: Facts not grounded in observed tool outputs or user-provided postmortem notes.

### 4.3 Scoping & Memory Hygiene

- Memory Bank retrieval is isolated per `user_id` scope so sessions from one user/environment do not leak into another user's context.
- Operators must not paste secrets, private keys, or PII into Playground or `:streamQuery` prompts.

---

## 5. Change Management & Review Governance

All production changes follow a Pull Request workflow into `main` with domain-appropriate review requirements:

| Change Category | Paths Affected | Required Reviewer(s) | Mandatory Pre-Merge Checks |
| :--- | :--- | :--- | :--- |
| **Agent Logic, Prompts & Tools** | `app/`, `src/k8s_investigator/` | Agent / Code Owner + SRE Reviewer | Preserve `root_agent` & `app` in `app/agent.py`; run `uv run pytest`; run `agents-cli eval run` and confirm scores meet pass bar. |
| **Security, Identity & Gateway Policies** | `deployment/terraform/`, `k8s_mcp_server/`, `app/app_utils/network.py` | Platform Security / Cloud Infra Owner | Verify least privilege (`DENY` mutations/secrets preserved); review `terraform plan` summary and get explicit user approval before any `--apply` / `terraform apply`. |
| **Evaluation Datasets & Judge Prompts** | `tests/eval/` | SRE / QA Lead | Verify new scenarios reflect real incident signatures; thresholds must not be relaxed solely to hide regressions. |
| **Telemetry & Alert Policies** | Cloud Monitoring alerts, GCS lifecycle rules, OTel env vars | Cloud Platform Owner | Verify OTel spans/logs export cleanly without breaking Agent Runtime startup or leaking secrets in logs. |
| **Secrets & State Hygiene** | Repo-wide | Any PR Author + Reviewer | Confirm `.gitignore` excludes `local.auto.tfvars` and `*.tfstate*`; API keys and tokens stay in **Google Cloud Secret Manager** (`k8s-mcp-auth-token`), never in code or commits. |

---

## 6. Evaluation & Release Pass Criteria

No code or prompt change is eligible for production rollout until both deterministic tests and LLM-as-judge evaluations pass after the final edit:

1. **Unit & Integration Test Gate (`100%` pass required)**:
   ```bash
   unset GEMINI_API_KEY GOOGLE_API_KEY
   uv run pytest tests/unit tests/integration tests/test_adk_agent.py tests/test_log_tools.py -v
   ```
2. **LLM-as-Judge Evaluation Gate ([tests/eval/eval_config.yaml](../../tests/eval/eval_config.yaml))**:
   ```bash
   agents-cli eval run --config tests/eval/eval_config.yaml --region global --qps 2
   ```
   - **Judge Model**: `projects/k8s-investigation-agent-517622/locations/global/publishers/google/models/gemini-3.8-flash` (1 to 5 rubric scale).
   - **Configured Metrics & Minimum Pass Thresholds**:
     - `k8s_root_cause_and_evidence >= 3.5` (root cause accuracy, verbatim evidence citations, actionable next steps)
     - `k8s_format_and_no_hallucination >= 3.5` (boxed terminal structure + zero invented pod names/timestamps/claims)
     - `k8s_tool_trajectory_and_grounding >= 3.5` (correct local log vs. live cluster tool selection, called `format_incident_report`, claims match tool responses)
   - **Release Decision Rule**: Mean scores should maintain our production quality bar (`>= 4.2` target, with `3.5` hard minimum per metric configured in `eval_config.yaml`). All individual case scores must be reviewed before approving deployment.

---

## 7. Telemetry & Data Access Governance

### 7.1 Telemetry Signals & Storage Locations

| Signal / Store | Configuration / Location | Contents Captured |
| :--- | :--- | :--- |
| **Cloud Trace** | `otel_to_cloud = True`, `OTEL_TRACES_SAMPLER=always_on`, `GOOGLE_CLOUD_AGENT_ENGINE_ENABLE_TELEMETRY=true`, `ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS=true` | Root `invoke_workflow` / `invoke_agent` traces, `generate_content` model spans, `execute_tool` & `MCP send` spans, durations, and token usage labels. |
| **Cloud Logging (Runtime & GenAI)** | `reasoning_engine_stdout` (`OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT=EVENT_ONLY`, `OTEL_SEMCONV_STABILITY_OPT_IN=gen_ai_latest_experimental`) | `gen_ai.client.inference.operation.details` events containing input prompts, model responses, tool declarations, and token counts. |
| **Cloud Logging (Gateway & Audit)** | `networkservices.googleapis.com/gateway_requests` and `cloudaudit.googleapis.com/data_access` | Agent Gateway `ALLOWED` (`200`) / `DENIED` (`403`) verdicts and GKE Kubernetes API audit logs attributed to the agent's SPIFFE ID. |
| **GCS Prompt Archive** | `gs://prompts_store_agent/completions/` (`OTEL_INSTRUMENTATION_GENAI_COMPLETION_HOOK=upload`, JSONL) | Full `*_inputs.jsonl`, `*_outputs.jsonl`, system instructions, and tool definitions for historical auditing and debugging. |
| **Cloud Monitoring & Alerts** | `prometheus.googleapis.com/gen_ai.*` + Alert Policy `alertPolicies/12485210933899015923` | Histograms for investigation duration (`gen_ai.invoke_agent.duration`), tool calls (`gen_ai.invoke_agent.tool_calls`), and token usage (`gen_ai.client.token.usage`); alerts if `p99 duration > 120s` OR `p99 tokens > 50,000`. |

### 7.2 Who Can Write vs. Read Telemetry Data

- **Runtime Write Permissions (Automated Workload Identity Only)**:
  The Agent Runtime SPIFFE identity holds only the minimum writer roles needed on `k8s-investigation-agent-517622`:
  - `roles/cloudtrace.agent` (write OTLP traces)
  - `roles/logging.logWriter` (write runtime & GenAI log events)
  - `roles/monitoring.metricWriter` (export OTel histograms & counters)
  - `roles/serviceusage.serviceUsageConsumer` (API quota attribution)
  - **Bucket-scoped** `roles/storage.objectAdmin` on `gs://prompts_store_agent` only (not project-wide `roles/storage.admin`)
- **Human Read & Audit Permissions**:
  - **SRE On-Call & Developers (Triage)**: Grant `roles/cloudtrace.user`, `roles/logging.viewer`, and `roles/monitoring.viewer` to inspect spans, error logs, latency trends, and budget alerts.
  - **Platform Security & Auditors (Full Prompt & Audit Logs)**: Grant `roles/logging.privateLogViewer` (for `data_access` audit trails) and bucket-scoped `roles/storage.objectViewer` on `gs://prompts_store_agent` only to authorized engineers/auditors because completion JSONL files contain complete prompt/tool transcripts.
- **Retention & Cleanup Policy**:
  - Treat `gs://prompts_store_agent/completions/` as sensitive operational telemetry: configure an object lifecycle deletion rule (recommended `30` days) before broad multi-user adoption, and delete temporary evaluation/demo buckets when tearing down sandbox environments.
