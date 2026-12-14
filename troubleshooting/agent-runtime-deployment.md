# Deploying `k8s-investigator` to GCP Agent Runtime

This guide covers configuring `agent_runtime` as the production deployment target with `agents-cli`, running the required pre-deploy verification checks, deploying to Vertex AI Agent Runtime, and embedding the captured outputs.

## 1. The 3 Deployment Targets in `agents-cli`

`agents-cli` supports three production deployment targets configured via `agents-cli-manifest.yaml` (or `--deployment-target`):

1. **`agent_runtime`**: Managed serverless Agent Runtime on Vertex AI / Gemini Platform (with built-in ADK SSE, `/a2a`, Reasoning Engine adapter routes, telemetry, and scaling).
2. **`cloud_run`**: Containerized serverless HTTP deployment via `gcloud run deploy`.
3. **`gke`**: Kubernetes deployment via Terraform + Docker build + `kubectl apply`.

---

## 2. Scaffolding `agent_runtime`

Run `agents-cli scaffold enhance` to configure `agent_runtime` and add the serving wrapper, Dockerfile, and Terraform templates:

```bash
unset GEMINI_API_KEY GOOGLE_API_KEY
agents-cli scaffold enhance --deployment-target agent_runtime --cicd-runner skip -y
uv sync --dev --extra eval
```

Key files added or updated:

- `agents-cli-manifest.yaml`: Sets `create_params.deployment_target: agent_runtime`.
- `app/fast_api_app.py` and `app/app_utils/` (`services.py`, `a2a.py`, `reasoning_engine_adapter.py`): Exposes ADK SSE, A2A, and Vertex AI Reasoning Engine routes sharing one session/artifact registry.
- `Dockerfile` and `.gcloudignore`: Container build definition for Agent Runtime.
- `deployment/terraform/`: Single-project Terraform configuration targeting `k8s-investigation-agent-517622` in `us-east1`.
- `deployment_metadata.json`: Tracks the deployed Agent Runtime resource ID and timestamp.

### Repository Compatibility Adjustments

Because our Python package lives under `src/k8s_investigator` (`pyproject.toml` uses `hatchling` with `packages = ["src/k8s_investigator"]`), three small fixes were needed after scaffolding:

1. **`app/agent.py`**: Export `app = App(root_agent=root_agent, name="app")` alongside `root_agent` because `app/fast_api_app.py` imports both.
2. **`Dockerfile`**: Add `COPY ./src ./src` next to `COPY ./app ./app` so `uv sync --frozen` inside the container finds and builds `k8s-investigator`.
3. **`pyproject.toml` and `tests/integration/test_agent.py`**: Set `addopts = "--import-mode=importlib"` (avoiding module-name collision between `tests/test_agent.py` and `tests/integration/test_agent.py`) and load `app/.env` in `tests/integration/test_agent.py` so Vertex AI ADC is active when running integration tests directly.

Verify configuration with:

```bash
agents-cli info
```

---

## 3. Pre-Deploy Checks and Validation

Before deploying to GCP Agent Runtime (as required by [GEMINI.md](../GEMINI.md)):

```bash
# 1. Run unit tests (29 passed)
uv run pytest tests/unit tests/test_*.py -v

# 2. Run integration tests against the FastAPI + A2A + Reasoning Engine server (7 passed)
unset GEMINI_API_KEY GOOGLE_API_KEY
uv run pytest tests/unit tests/integration -v

# 3. Rerun eval suite against the updated serving setup (3/3 cases scored 5.0/5)
unset GEMINI_API_KEY GOOGLE_API_KEY
agents-cli eval run --config tests/eval/eval_config.yaml --region global --qps 2

# 4. Validate APIs, IAM permissions, and engine settings without creating resources
unset GEMINI_API_KEY GOOGLE_API_KEY
agents-cli deploy --deployment-target agent_runtime --project k8s-investigation-agent-517622 --dry-run
```

Observed `--dry-run` validation output:

- `APIs enabled: aiplatform.googleapis.com`
- `Target engine: creates a new engine named 'k8s-investigator'`
- `IAM permissions: aiplatform.reasoningEngines.create granted`
- `project=k8s-investigation-agent-517622, region=us-east1` (`cpu: 1`, `memory: 4Gi`, `min_instances: 0`, `max_instances: 10`, `container_concurrency: 8`)

![Pre-deploy eval scorecard and dry-run validation](images/05-agent-runtime-predeploy-eval-and-dryrun.jpg)

---

## 4. Deploying to GCP Agent Runtime

Deploy the agent:

```bash
unset GEMINI_API_KEY GOOGLE_API_KEY
agents-cli deploy --deployment-target agent_runtime --project k8s-investigation-agent-517622
```

![Agent Runtime deployment running in Vertex AI](images/06-agent-runtime-deploy-running.jpg)

Deployment result (`4m17s`, `exit code 0`):

- **Agent Runtime ID**: `projects/791057061769/locations/us-east1/reasoningEngines/8474216490734714880`
- **Service Account**: `service-791057061769@gcp-sa-aiplatform-re.iam.gserviceaccount.com`
- **Metadata**: Recorded automatically in [deployment_metadata.json](../deployment_metadata.json)

![Agent Runtime deployment succeeded output](images/08-agent-runtime-deploy-success.jpg)

### Verifying the Deployed Agent

List active deployments in `us-east1`:

```bash
unset GEMINI_API_KEY GOOGLE_API_KEY
agents-cli deploy --list --project k8s-investigation-agent-517622
```

---

## 5. How to Use the Deployed Agent

Callers targeting the Reasoning Engine endpoint (`projects/791057061769/locations/us-east1/reasoningEngines/8474216490734714880`) need Vertex AI Reasoning Engine query permission (such as `roles/aiplatform.user`) on `k8s-investigation-agent-517622`.

### Option A: `agents-cli run` (Terminal + Multi-Turn Sessions)

```bash
unset GEMINI_API_KEY GOOGLE_API_KEY
agents-cli run "Investigate these pasted logs:
2026-12-13T10:01:49Z INFO pod/billing-api Memory limit 256Mi, current RSS 255Mi
2026-12-13T10:01:50Z ERROR kernel Out of memory: Killed process 88 (java)
2026-12-13T10:01:51Z WARN kubelet Pod billing-api State: Terminated Reason: OOMKilled ExitCode: 137" \
  --mode adk \
  --url https://us-east1-aiplatform.googleapis.com/v1/projects/791057061769/locations/us-east1/reasoningEngines/8474216490734714880
```

![Remote CLI response from GCP Agent Runtime](images/09-agent-runtime-cli-run-response.png)

Continue the same session using the `Session:` ID printed at the bottom of the response:

```bash
agents-cli run "What memory limit should I increase it to?" \
  --mode adk \
  --url https://us-east1-aiplatform.googleapis.com/v1/projects/791057061769/locations/us-east1/reasoningEngines/8474216490734714880 \
  --session-id 7335795895230791680
```

### Option B: Google Cloud Console Playground

1. Open `https://console.cloud.google.com/vertex-ai/agents/agent-engines/locations/us-east1/agent-engines/8474216490734714880?project=k8s-investigation-agent-517622`.
2. Click **Playground** in the left navigation bar to chat interactively and view **Dashboard**, **Sessions**, and **Traces**.

![Playground greeting and capability overview in Google Cloud Console](images/13-agent-runtime-playground-intro.jpg)

![Playground multi-turn cluster investigation capabilities overview](images/14-agent-runtime-playground-capabilities.jpg)

![Playground session running tool calls in Google Cloud Console](images/11-agent-runtime-playground-tool-events.jpg)

![Playground root-cause response output in Google Cloud Console](images/12-agent-runtime-playground-response.jpg)

### Option C: Direct REST / `curl` (`:streamQuery` in Cloud Shell)

```bash
curl -sS -X POST \
  -H "Authorization: Bearer $(gcloud auth print-access-token)" \
  -H "Content-Type: application/json" \
  "https://us-east1-aiplatform.googleapis.com/v1/projects/791057061769/locations/us-east1/reasoningEngines/8474216490734714880:streamQuery" \
  -d '{"class_method":"async_stream_query","input":{"user_id":"cloud-shell-user","message":"Investigate these pasted logs:\n2026-12-14T10:00:01Z INFO pod/billing-api Memory limit 256Mi, current RSS 255Mi\n2026-12-14T10:00:02Z ERROR kernel Out of memory: Killed process 88 (java)\n2026-12-14T10:00:03Z WARN kubelet Pod billing-api State: Terminated Reason: OOMKilled ExitCode: 137"}}' \
  | jq -r '.content.parts[]? | if .function_call then "[tool] " + .function_call.name elif .text then .text else empty end'
```

![Streamed tool calls and boxed response from curl :streamQuery](images/10-agent-runtime-curl-streamquery-response.png)

*(Add `"session_id": "<SESSION_ID>"` inside `"input"` to continue an existing conversation.)*

### Option D: Python Client (`google.auth` + `requests`)

```python
import json
import google.auth
import google.auth.transport.requests
import requests

creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
creds.refresh(google.auth.transport.requests.Request())

url = "https://us-east1-aiplatform.googleapis.com/v1/projects/791057061769/locations/us-east1/reasoningEngines/8474216490734714880:streamQuery"
resp = requests.post(
    url,
    headers={"Authorization": f"Bearer {creds.token}"},
    json={
        "class_method": "async_stream_query",
        "input": {"user_id": "alertmanager", "message": "Investigate these pasted logs: ..."},
    },
    stream=True,
    timeout=120,
)
resp.raise_for_status()

for line in resp.iter_lines(decode_unicode=True):
    if line:
        event = json.loads(line)
        for part in (event.get("content") or {}).get("parts", []):
            if "text" in part:
                print(part["text"])
```

> **Note on cluster reachability from Agent Runtime:** Hosted agent inference works immediately on Agent Runtime (`GOOGLE_CLOUD_LOCATION=global`), whereas live `kubectl` inspection tools running inside the hosted container can only reach Kubernetes clusters accessible over GCP networking/VPC (not a local developer cluster). Securely connecting the hosted agent to remote clusters is covered by MCP integration in Pillar 2.

---

## 6. Troubleshooting: `403 Cloud Resource Manager API` in `reasoning_engine_stderr`

When deploying directly with `agents-cli deploy` (before running `deployment/terraform/single-project/apis.tf`), container startup sets `GOOGLE_CLOUD_AGENT_ENGINE_ENABLE_TELEMETRY=true`. ADK's GCP resource detector (`google/adk/telemetry/_gcp_resource.py`, `_fetch_project`) then calls `cloudresourcemanager.googleapis.com` to read project metadata and logs a `403 PermissionDenied (SERVICE_DISABLED)` traceback in Cloud Logging if that API is not enabled yet.

Fix by enabling the Cloud Resource Manager API (already included in `bootstrap_services` inside `deployment/terraform/single-project/apis.tf`):

```bash
gcloud services enable cloudresourcemanager.googleapis.com --project=k8s-investigation-agent-517622
```

Verify the Reasoning Engine service account already holds `resourcemanager.projects.get` (included in `roles/aiplatform.reasoningEngineServiceAgent`):

```bash
gcloud projects get-iam-policy k8s-investigation-agent-517622 \
  --flatten="bindings[].members" \
  --filter="bindings.members:service-791057061769@gcp-sa-aiplatform-re.iam.gserviceaccount.com" \
  --format="table(bindings.role)"
```

Once `cloudresourcemanager.googleapis.com` is enabled and the service is redeployed, OpenTelemetry metrics populate cleanly on the **Gemini Platform -> Deployments -> k8s-investigator -> Dashboard** view (sessions, invocations, P95 agent latency, and input/output token counts) with zero `403` errors in Cloud Logging:

![Gemini Platform Agent Runtime dashboard showing OpenTelemetry latency and token metrics](images/07-agent-runtime-dashboard-telemetry.jpg)
