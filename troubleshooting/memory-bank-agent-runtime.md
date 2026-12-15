# Persistent Cross-Session Memory via Vertex AI Memory Bank

This runbook documents configuring **Vertex AI Agent Platform Memory Bank** for `k8s-investigator` so the agent automatically saves resolved Kubernetes incident root causes and remediations after each investigation and recalls past incidents across separate sessions.

## 1. Architecture & Why Memory Bank Matters

Short-term **session state** lets an agent remember messages within one conversation thread, but once an operator starts a new session days later, that context is gone. **Memory Bank** adds long-term structured memory scoped by `user_id` so recurring outages (for example, a microservice returning to `CrashLoopBackOff`) start with historical context instead of from scratch:

![Why Memory Bank architecture diagram](../docs/images/02-why-memory-bank.jpg)

```mermaid
sequenceDiagram
    autonumber
    participant Op as On-Call Engineer (user_id)
    participant S1 as Agent Runtime (Session 1)
    participant CB as after_agent_callback (save_investigation_to_memory)
    participant MB as Vertex AI Memory Bank (reasoningEngines/.../memories)
    participant S2 as Agent Runtime (Session 2)

    Op->>S1: Investigate payment-service OOMKilled + remediation note
    S1-->>Op: Structured incident report (OOMKilled Exit Code 137, 128Mi limit)
    S1->>CB: Agent turn finishes
    CB->>MB: add_session_to_memory() triggers async GenerateMemories
    Note over MB: Distills durable fact scoped to user_id
    Op->>S2: New session days later: "payment-service is crashing again"
    S2->>MB: PreloadMemoryTool + load_memory(query)
    MB-->>S2: Returns prior 128Mi -> 512Mi & GOMEMLIMIT=400MiB fact
    S2-->>Op: Summarizes prior root cause & fix before deeper inspection
```

---

## 2. Implementation Across All Serving Paths

1. **Shared Memory & Target Resolution** ([app/app_utils/services.py](../app/app_utils/services.py)):
   - Added `MEMORY_SERVICE_URI = "shared://memory"` and registered the `"shared"` scheme on ADK's service registry (`get_memory_service()`).
   - Added `_resolve_agent_engine_target(raw_engine_id)` so either a full resource path (`projects/<num>/locations/<loc>/reasoningEngines/<id>`) or a bare engine ID resolves to a regional Vertex AI location (for example `us-east1`, avoiding `global` lookup errors) and passes the bare numeric engine ID to `VertexAiMemoryBankService` and `VertexAiSessionService`.
   - Falls back cleanly to `InMemoryMemoryService` for local development (`agents-cli run` / `pytest` / evals) when `GOOGLE_CLOUD_AGENT_ENGINE_ID` and `MEMORY_BANK_AGENT_ENGINE_ID` are unset.
2. **Unified Runtime & Web Wiring** ([app/fast_api_app.py](../app/fast_api_app.py), [app/app_utils/reasoning_engine_adapter.py](../app/app_utils/reasoning_engine_adapter.py)):
   - Passed `memory_service_uri=services.MEMORY_SERVICE_URI` into `get_fast_api_app(...)` (ADK Web UI and SSE routes).
   - Passed `memory_service=services.get_memory_service()` into `Runner(...)` inside `lifespan` (A2A server path).
   - Passed `memory_service_builder=services.get_memory_service` into `AdkApp(...)` inside `get_runtime()` (Vertex AI Agent Runtime `:query` / `:streamQuery` / Playground).
3. **Agent Tools & Persistence Callback** ([src/k8s_investigator/adk_agent.py](../src/k8s_investigator/adk_agent.py)):
   - Attached `PreloadMemoryTool()` (automatically injects `<PAST_CONVERSATIONS>` context on every turn) and `load_memory_tool` (on-demand semantic search by service, namespace, pod, or failure signature).
   - Updated `ADK_INSTRUCTION` so the investigator checks Memory Bank before diagnosing recurring issues and cites prior incidents accurately without confusing historical facts with current cluster evidence.
   - Attached `after_agent_callback=save_investigation_to_memory`, which calls `await callback_context.add_session_to_memory()` and also persists structured incident findings from `format_incident_report` directly via Vertex AI `direct_memories_source` (`_persist_direct_memory_fact`, topic `k8s_incident_findings`) so autonomous cluster diagnoses (even when the user provides zero runbook hints) are consolidated into Memory Bank.
   - Guarded `load_logs_from_path` and [`LogStore.from_files`](../src/k8s_investigator/log_tools.py) against broad directory paths (`.`, `/`), dependency trees (`.venv`, `.git`), binaries, and oversized bundles so ADK Web UI queries never OOM-kill containers.
4. **Unit & Regression Coverage** ([tests/unit/test_memory_bank.py](../tests/unit/test_memory_bank.py), [tests/test_log_tools.py](../tests/test_log_tools.py), [tests/test_adk_agent.py](../tests/test_adk_agent.py)):
   - Verified engine path/region resolution, local-vs-Vertex memory service switching, `save_investigation_to_memory` callback + direct structured persistence, cross-session recall via `PreloadMemoryTool`, and broad log-path safeguards.

---

## 3. Baseline Console State & Pre-Deploy Verification

Before deploying Memory Bank integration, the **Memories** view in Google Cloud Console (`reasoningEngines/8474216490734714880/memories`) starts empty with zero stored facts:

![Vertex AI Agent Platform Memories baseline empty state](./images/72-memory-bank-console-empty.jpg)
*Baseline Agent Platform **Memories** tab (`Unstructured` and `Structured` filters, empty table prior to enabling Memory Bank).*

All unit tests, live integration tests (`19 passed`), pre-deploy `agents-cli eval run` checks (`5.0/5` across all 3 eval cases), and `agents-cli deploy -d agent_runtime --dry-run` passed before rolling out the update:

![Pre-deploy unit, integration, and eval checks running](./images/73-memory-bank-predeploy-tests.jpg)
*Pre-deploy `uv run pytest tests/unit tests/integration -v` (`19 passed in 94.97s`) followed by `agents-cli eval run --config tests/eval/eval_config.yaml --region global --qps 2`.*

![Pre-deploy verification summary and readiness check](./images/74-memory-bank-deploy-summary.jpg)
*Pre-deploy verification scorecard (`5.0000` mean score, `1.0000` pass rate) and `--dry-run` confirmation preserving `K8S_MCP_URL` and `MCP_AUTH_TOKEN`.*

---

## 4. Deploying & Testing Cross-Session Recall Live

Deploy the updated agent to Vertex AI Agent Runtime while preserving remote GKE MCP connectivity:

```bash
unset GEMINI_API_KEY GOOGLE_API_KEY && agents-cli deploy -d agent_runtime \
  --project k8s-investigation-agent-517622 \
  --region us-east1 \
  --env-vars K8S_MCP_URL=http://34.138.104.226:8080/mcp \
  --secrets MCP_AUTH_TOKEN=k8s-mcp-auth-token:latest \
  --no-confirm-project
```

### Live Cross-Session Verification Results

Tested end-to-end against `projects/791057061769/locations/us-east1/reasoningEngines/8474216490734714880` for `user_id="sre-memory-demo"`:

1. **Session 1 (`1898275489273872384`)**: Submitted `payment-service` `OOMKilled` (`Exit Code: 137`, `128Mi` memory limit during Stripe webhook batch flush) along with the verified remediation (`128Mi` -> `512Mi`, `GOMEMLIMIT=400MiB`). The agent produced a `98%` confidence `OOMKILLED_EXIT_137` report and triggered `save_investigation_to_memory`.
2. **Async Memory Generation (~10 seconds)**: Polling `async_search_memory` and `GET /v1beta1/.../memories?filter=scope.user_id%3Dsre-memory-demo` returned 1 extracted fact:
   - Resource: `projects/791057061769/locations/us-east1/reasoningEngines/8474216490734714880/memories/3964623975237025792`
   - Fact: `"Raising the memory limit from 128Mi to 512Mi and setting GOMEMLIMIT=400MiB resolved the OOMKilled outage for the payment-api container in the checkout-prod namespace during a Stripe webhook batch flush on December 14, 2026."`
3. **Session 2 (`8892365710580252672`)**: In a brand-new session for `user_id="sre-memory-demo"`, asked what previously caused `payment-service` in `checkout-prod` to crash and how it was fixed. The agent invoked `load_memory` and immediately recalled both the root cause (`OOMKilled` at `128Mi` during Stripe webhook batch flush) and the exact remediation (`128Mi` -> `512Mi`, `GOMEMLIMIT=400MiB`).

![Live cross-session Memory Bank verification output](./images/75-memory-bank-live-cross-session-test.jpg)
*End-to-end Memory Bank test against live Agent Runtime: Session 1 investigation report, async memory extraction (`memories/3964623975237025792`), and Session 2 cross-session recall.*

### Live Playground-Scoped Pod Recall (`nginx-777d77594-skscq`)

Verified with `user_id="vais-query-reasoning-engine"` (the scope used by Google Cloud Console's Playground UI) and custom Memory Bank topic `k8s_incident_findings`:

1. **Session 1 (`6558375203695493120`)**: Asked `"what is the issue with nginx-777d77594-skscq in the default ns ?"` with no manual notes. The agent inspected live GKE via MCP (`get_pod_details`, `get_k8s_events`, `fetch_pod_logs`) and identified `IMAGE_PULL_BACKOFF` (`nginx123:abc` not found in `docker.io/library/nginx123:abc`).
2. **Immediate Persistence**: `GET /v1beta1/.../memories?filter=scope.user_id%3Dvais-query-reasoning-engine` returned `memories/4847329502201643008` with the full diagnosis and next step.
3. **Session 2 (`3987945716373782528`)**: In a brand-new session under the same user scope, `"what was the issue with nginx-777d77594-skscq in default ns ?"` immediately recalled the `ImagePullBackOff` / `ErrImagePull` root cause (`nginx123` / `nginx123:abc`) via `PreloadMemoryTool`.

![Agent Platform Playground fresh-session recall for nginx-777d77594-skscq](./images/76-memory-bank-playground-nginx-recall.jpg)
*Fresh Playground session (`775753282151776256`) recalling the prior `nginx-777d77594-skscq` `ImagePullBackOff` diagnosis (`nginx123:abc`) in a single turn via `PreloadMemoryTool` without re-querying GKE.*

> [!NOTE]
> Memories are scoped per `user_id`. Cloud Console Playground uses `user_id="vais-query-reasoning-engine"`, whereas standalone ADK Web UI (`/dev-ui/?userId=user` on Cloud Run or GKE) uses `user_id="user"` and only shares the same cluster/Memory Bank setup if deployed with matching `K8S_MCP_URL`, `MCP_AUTH_TOKEN`, and `GOOGLE_CLOUD_AGENT_ENGINE_ID`.

Inspect persisted memories directly via REST or in the Cloud Console:

```bash
curl -sS \
  -H "Authorization: Bearer $(gcloud auth print-access-token)" \
  "https://us-east1-aiplatform.googleapis.com/v1beta1/projects/791057061769/locations/us-east1/reasoningEngines/8474216490734714880/memories?filter=scope.user_id%3Dsre-memory-demo"
```

- **Console Memories Tab**: [View Memories in Agent Platform](https://console.cloud.google.com/vertex-ai/agents/agent-engines/locations/us-east1/agent-engines/8474216490734714880/memories?project=k8s-investigation-agent-517622)
