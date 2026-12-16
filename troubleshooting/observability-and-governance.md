# OpenTelemetry Observability, Cost Budget Alerts & Agent Governance

This runbook documents **Pillar 4 (`OPTIMIZE`)**: enabling full **OpenTelemetry** telemetry and prompt/response capture (`EVENT_ONLY` + `ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS=true`), archiving GenAI prompt/completion JSONL files in **Cloud Storage (`gs://prompts_store_agent/completions/`)**, inspecting **Cloud Trace** spans and **Cloud Logging** events, creating a **Cloud Monitoring** token/duration budget alert policy (`alertPolicies/12485210933899015923`), and codifying operational rules in [docs/governance/agent-governance.md](../docs/governance/agent-governance.md).

---

## 1. Architecture Overview (Cloud Trace, Cloud Logging, GCS & Cloud Monitoring)

![OpenTelemetry Observability and Governance Architecture](../docs/images/08-observability-governance-architecture.jpg)

---

## 2. Step 1: Enable Prompt/Response Capture & Attach `gs://prompts_store_agent`

### 2.1 Why `EVENT_ONLY` + `ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS=true`

Without changing any agent investigation logic or installing external tracing libraries, ADK Python exports OpenTelemetry spans, logs, and metrics natively via `app/fast_api_app.py` (`otel_to_cloud = True`, `OTEL_TRACES_SAMPLER = always_on`).

> **Important ADK + Memory Bank Finding Caught During Smoke Testing**:
> Setting `OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT=SPAN_AND_EVENT` triggered an upstream `opentelemetry-util-genai` crash (`TypeError: Object of type LoadMemoryResponse is not JSON serializable`) when serializing `load_memory` tool responses into OTel spans (`_invocation.py`). Switching to ADK Python's official `EVENT_ONLY` mode avoids span serialization errors while capturing full input/output text cleanly in `gen_ai.client.inference.operation.details` log events and ADK spans.

### 2.2 Create `gs://prompts_store_agent` & Grant SPIFFE `objectAdmin`

```bash
# 1. Create multi-region US bucket for GenAI prompt/response JSONL archives
gcloud storage buckets create gs://prompts_store_agent \
  --project=k8s-investigation-agent-517622 \
  --location=us \
  --uniform-bucket-level-access

# 2. Grant bucket-scoped write permission to the agent's SPIFFE identity
gcloud storage buckets add-iam-policy-binding gs://prompts_store_agent \
  --member="principal://agents.global.org-626569433391.system.id.goog/resources/aiplatform/projects/791057061769/locations/us-east1/reasoningEngines/8474216490734714880" \
  --role="roles/storage.objectAdmin"
```

### 2.3 Redeploy Agent Runtime With Telemetry & GCS Upload Env Vars

```bash
unset GEMINI_API_KEY GOOGLE_API_KEY
agents-cli deploy -d agent_runtime \
  --project k8s-investigation-agent-517622 \
  --region us-east1 \
  --update-only \
  --agent-identity \
  --agent-gateway-egress "projects/791057061769/locations/us-east1/agentGateways/k8s-investigator-gateway" \
  --env-vars "K8S_MCP_URL=http://34.138.104.226:8080/mcp,MCP_AUTH_MODE=spiffe,OTEL_SERVICE_NAME=k8s-investigator,GOOGLE_CLOUD_AGENT_ENGINE_ENABLE_TELEMETRY=true,OTEL_SEMCONV_STABILITY_OPT_IN=gen_ai_latest_experimental,OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT=EVENT_ONLY,ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS=true,LOGS_BUCKET_NAME=prompts_store_agent,OTEL_INSTRUMENTATION_GENAI_COMPLETION_HOOK=upload,OTEL_INSTRUMENTATION_GENAI_UPLOAD_BASE_PATH=gs://prompts_store_agent/completions,OTEL_INSTRUMENTATION_GENAI_UPLOAD_FORMAT=jsonl" \
  --secrets MCP_AUTH_TOKEN=k8s-mcp-auth-token:latest \
  --no-confirm-project
```

Verified **Gemini Platform -> `k8s-investigator` -> Service configuration -> Observability** showing telemetry instrumentation, Cloud Logging, `prompts_store_agent/completions`, and environment variables active:

![Gemini Platform Service Configuration showing Observability and GCS prompt store enabled](images/99-observability-service-config-telemetry.png)

**Cloud Storage -> Buckets** confirming `prompts_store_agent` (`Multi-region us`, `Not public`):

![Cloud Storage Buckets list showing prompts_store_agent](images/100-observability-gcs-prompts-bucket.png)

### 2.4 Verify JSONL Prompt & Response Uploads in GCS

```bash
curl -sS -X POST \
  -H "Authorization: Bearer $(gcloud auth print-access-token)" \
  -H "Content-Type: application/json" \
  "https://us-east1-aiplatform.googleapis.com/v1/projects/791057061769/locations/us-east1/reasoningEngines/8474216490734714880:streamQuery" \
  -d '{"class_method":"async_stream_query","input":{"user_id":"gcs-prompt-verify","message":"Investigate issue with nginx pod in default namespace and summarize briefly."}}'

gcloud storage ls -r gs://prompts_store_agent/
```

Observed CLI output confirming `12` JSONL files written under `gs://prompts_store_agent/completions/`:

```text
gs://prompts_store_agent/completions/:
gs://prompts_store_agent/completions/41a60c68-0baa-4bac-932a-e1922fabcf30_inputs.jsonl
gs://prompts_store_agent/completions/41a60c68-0baa-4bac-932a-e1922fabcf30_outputs.jsonl
gs://prompts_store_agent/completions/62c6ef09-9179-4dd1-996b-3762b2aa2f47_inputs.jsonl
gs://prompts_store_agent/completions/62c6ef09-9179-4dd1-996b-3762b2aa2f47_outputs.jsonl
gs://prompts_store_agent/completions/80fadea2-4142-4289-ab71-f2eb73d33450_inputs.jsonl
gs://prompts_store_agent/completions/80fadea2-4142-4289-ab71-f2eb73d33450_outputs.jsonl
gs://prompts_store_agent/completions/a4c852c0f7a6d69b4497ebce4aee6b6415c2dbcabbb6b3a42a93b4d1208d9e56_system_instruction.jsonl
gs://prompts_store_agent/completions/c78339ec-e044-4ae1-9ccb-38d0943f8f71_inputs.jsonl
gs://prompts_store_agent/completions/c78339ec-e044-4ae1-9ccb-38d0943f8f71_outputs.jsonl
gs://prompts_store_agent/completions/dad1e134-d1c9-4556-a171-303cb0b0b3bf_inputs.jsonl
gs://prompts_store_agent/completions/dad1e134-d1c9-4556-a171-303cb0b0b3bf_outputs.jsonl
gs://prompts_store_agent/completions/df7e8db0f8224be99075bc0cbb8ccbf5d12bed2d19ed701c0de8c04d0ea7db7c_tool.definitions.jsonl
```

Sample uploaded payload (`gcloud storage cat gs://prompts_store_agent/completions/41a60c68-0baa-4bac-932a-e1922fabcf30_inputs.jsonl | head -c 260`):

```json
{"role":"user","parts":[{"content":"Investigate issue with nginx pod in default namespace and summarize briefly.","type":"text"}],"name":null,"index":0}
{"role":"assistant","parts":[{"arguments":{"namespace":"default"},"name":"get_cluster_pods","id":"call_7779872316773062830","type":"tool_call"}],"name":null,"index":1}
```

---

## 3. Step 2: Inspect Distributed Traces & Cloud Logging

### 3.1 Query Multi-Span Traces & Inference Log Events via CLI

```bash
# 1. Inspect latest multi-span Cloud Traces via Trace v1 API
curl -sS -H "Authorization: Bearer $(gcloud auth print-access-token)" \
  "https://cloudtrace.googleapis.com/v1/projects/k8s-investigation-agent-517622/traces?view=COMPLETE&orderBy=start%20desc&pageSize=10" | \
  python3 -c 'import json,sys; d=json.load(sys.stdin); [print("Trace:", t["traceId"], "spans:", len(t.get("spans",[])), [s["name"] for s in t.get("spans",[])[:8]]) for t in d.get("traces",[]) if len(t.get("spans",[]))>1]'
```

Verified output showing end-to-end ADK, Gemini LLM, Memory Bank, and MCP spans:

```text
Trace: d9e76f07338125e13c9724201f294172 spans: 10 ['invoke_workflow k8s_investigation_agent', 'invoke_agent k8s_investigation_agent', 'MCP send tools/list', 'generate_content gemini-3.8-flash', 'execute_tool get_cluster_pods', 'MCP send tools/call get_cluster_pods', 'generate_content gemini-3.8-flash', 'execute_tool get_pod_details']
Trace: 5acc298cf4d25d3870f02b26dc0a9272 spans: 20 ['invoke_workflow k8s_investigation_agent', 'invoke_agent k8s_investigation_agent', 'MCP send tools/list', 'generate_content gemini-3.8-flash', 'execute_tool load_memory', 'execute_tool get_cluster_pods', 'MCP send tools/call get_cluster_pods', 'execute_tool (merged)']
```

```bash
# 2. Query structured GenAI prompt/response inference logs in Cloud Logging
gcloud logging read \
  'logName:"reasoning_engine_stdout" AND labels."event.name"="gen_ai.client.inference.operation.details" AND labels."gen_ai.agent.name"="k8s_investigation_agent"' \
  --project=k8s-investigation-agent-517622 --limit=2 \
  --format='json(timestamp,labels."gen_ai.conversation.id",labels."gen_ai.request.model",labels."gen_ai.usage.input_tokens",labels."gen_ai.usage.output_tokens")'
```

### 3.2 Agent Platform Traces & Cloud Trace Explorer Views

**Session view** summarizing per-session duration, model calls, tool calls, and token usage:

![Agent Platform Traces Session view](images/101-observability-traces-session-view.png)

**Timeline waterfall view** (`5acc298cf4d25d3870f02b26dc0a9272`, `48.542s`, `20` spans, `24.6K (in) | 3.6K (out)` tokens) showing every step duration alongside the captured boxed report output:

![Agent Platform Trace Timeline view showing 20 spans and boxed report](images/102-observability-trace-timeline-spans.png)

**Graph DAG view** visualizing parent-child relationships across `invoke_workflow`, `invoke_agent`, `generate_content`, and `MCP send tools/call`:

![Agent Platform Trace Graph view](images/103-observability-trace-graph-view.png)

**Cloud Trace Explorer** with inline correlated **Logs & events** (`LoadBalancerLogEntry` / `agentGateway` + `reasoning_engine_stdout` tied directly to each trace span):

![Cloud Trace Explorer showing spans with inline correlated logs and events](images/104-observability-cloud-trace-correlated-logs.png)

---

## 4. Step 3: Investigation Metrics & Cloud Monitoring Budget Alert Policy

Google ADK `2.16.1` automatically instruments and exports OpenTelemetry histograms over `telemetry.googleapis.com` to **Cloud Monitoring (`prometheus.googleapis.com/*`)** with zero custom instrumentation code:

| Metric | Cloud Monitoring Metric Type | Kind / Unit | Verified Sample Observation |
| :--- | :--- | :--- | :--- |
| **Duration per investigation** | `prometheus.googleapis.com/gen_ai.invoke_agent.duration/histogram` | `CUMULATIVE DISTRIBUTION` (`s`) | Mean `34.72s` across `2` runs |
| **Tool calls per investigation** | `prometheus.googleapis.com/gen_ai.invoke_agent.tool_calls/histogram` | `CUMULATIVE DISTRIBUTION` (`{tool_call}`) | Mean `4` calls per run |
| **Tokens per model operation** | `prometheus.googleapis.com/gen_ai.client.token.usage/histogram` | `CUMULATIVE DISTRIBUTION` (`{token}`) | Input mean `12,094.6` / output `588.1` (`gemini-3.8-flash`) |

### 4.1 Create the `p99` Budget Alert Policy via `gcloud`

Because `prometheus.googleapis.com/.../histogram` metrics use kind `CUMULATIVE` and value type `DISTRIBUTION`, Cloud Monitoring requires two-stage aggregation (`ALIGN_DELTA` per series followed by `REDUCE_PERCENTILE_99` cross-series):

```bash
cat <<'EOF' > /tmp/k8s_investigator_budget_policy.json
{
  "displayName": "k8s-investigator investigation budget exceeded (duration or tokens)",
  "combiner": "OR",
  "enabled": true,
  "documentation": {
    "content": "Owner: Platform / SRE Team (k8s-investigator). Alert fires when p99 investigation duration exceeds 120s or p99 GenAI token usage exceeds 50,000 tokens.",
    "mimeType": "text/markdown"
  },
  "conditions": [
    {
      "displayName": "p99 investigation duration > 120s",
      "conditionThreshold": {
        "filter": "resource.type = \"prometheus_target\" AND metric.type = \"prometheus.googleapis.com/gen_ai.invoke_agent.duration/histogram\"",
        "comparison": "COMPARISON_GT",
        "thresholdValue": 120,
        "duration": "0s",
        "trigger": {"count": 1},
        "aggregations": [
          {
            "alignmentPeriod": "300s",
            "perSeriesAligner": "ALIGN_DELTA",
            "crossSeriesReducer": "REDUCE_PERCENTILE_99"
          }
        ]
      }
    },
    {
      "displayName": "p99 token usage > 50,000 tokens",
      "conditionThreshold": {
        "filter": "resource.type = \"prometheus_target\" AND metric.type = \"prometheus.googleapis.com/gen_ai.client.token.usage/histogram\"",
        "comparison": "COMPARISON_GT",
        "thresholdValue": 50000,
        "duration": "0s",
        "trigger": {"count": 1},
        "aggregations": [
          {
            "alignmentPeriod": "300s",
            "perSeriesAligner": "ALIGN_DELTA",
            "crossSeriesReducer": "REDUCE_PERCENTILE_99"
          }
        ]
      }
    }
  ]
}
EOF

gcloud monitoring policies create \
  --project=k8s-investigation-agent-517622 \
  --policy-from-file=/tmp/k8s_investigator_budget_policy.json
```

Verified created policy (`gcloud monitoring policies list`):

```text
Created alert policy [projects/k8s-investigation-agent-517622/alertPolicies/12485210933899015923].
[
  {
    "combiner": "OR",
    "displayName": "k8s-investigator investigation budget exceeded (duration or tokens)",
    "enabled": true,
    "name": "projects/k8s-investigation-agent-517622/alertPolicies/12485210933899015923"
  }
]
```

**Cloud Monitoring -> Policy details** showing live `gen_ai.invoke_agent.duration` (`50.944 s`) plotted cleanly below the `2min` (`120,000 ms`) threshold:

![Cloud Monitoring budget alert policy details plotting gen_ai.invoke_agent.duration](images/105-observability-monitoring-alert-policy-details.png)

**Cloud Monitoring -> Alerting summary** confirming the policy is enabled with `0` alerts firing:

![Cloud Monitoring Alerting overview showing policy enabled](images/106-observability-monitoring-alerting-summary.png)

---

## 5. Step 4: Formal Agent Governance Specification

All operational, security, Memory Bank, change-management, evaluation, and telemetry access controls are documented in **[docs/governance/agent-governance.md](../docs/governance/agent-governance.md)** (`Version 1.0`, `Approved & Enforced`).
