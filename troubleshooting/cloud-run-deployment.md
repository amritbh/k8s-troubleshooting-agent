# Deploying `k8s-investigator` to Google Cloud Run (Custom VPC, Cloud NAT & `ALLOWED_CIDRS`)

This runbook documents switching the deployment target to `cloud_run`, provisioning the custom VPC egress and Cloud NAT setup, implementing the `ALLOWED_CIDRS` IP allowlist middleware, exposing the service publicly for the demo, and verifying the live endpoint.

## 1. Network Architecture

![Deploy to Cloud Run Network Setup](images/16-cloud-run-network-setup.jpg)

Components configured in `us-east1`:

- **Custom VPC (`k8s-agent-prod-vpc`)**: Isolated regional VPC with custom subnet mode.
- **Private Egress Subnet (`k8s-agent-egress-subnet`, `10.10.0.0/24`)**: Enables **Private Google Access** so outbound calls to Vertex AI, Cloud Logging, and Cloud Trace stay on Google's internal network.
- **Cloud Router (`k8s-agent-router`) + Cloud NAT (`k8s-agent-nat`)**: Provides controlled outbound internet egress from the private egress subnet without assigning public IPs to containers.
- **Cloud Run Service (`k8s-investigator`)**: Configured with **Direct VPC Egress** (`--vpc-egress=all-traffic`) into `k8s-agent-egress-subnet`, `ingress=all` for HTTPS ingress, and `ALLOWED_CIDRS` IP filtering at the FastAPI ASGI layer.
- **`ALLOWED_CIDRS` Middleware ([app/app_utils/network.py](../app/app_utils/network.py))**:
  - `*` (or unset): Allows public internet traffic (used for this demo).
  - Comma-separated CIDRs/IPs (for example `10.0.0.0/8,203.0.113.10/32`): Allows matching client IPs (`X-Forwarded-For` / client host) and returns HTTP `403 Forbidden` to any other caller.

---

## 2. Scaffolding `cloud_run` & Implementing `ALLOWED_CIDRS`

Switch the project deployment target in `agents-cli-manifest.yaml` and sync dependencies:

```bash
unset GEMINI_API_KEY GOOGLE_API_KEY
agents-cli scaffold enhance --deployment-target cloud_run --cicd-runner skip -y
uv sync --dev --extra eval
```

Middleware and Terraform additions:

- **[app/app_utils/network.py](../app/app_utils/network.py) & [app/fast_api_app.py](../app/fast_api_app.py)**: Pure ASGI `AllowedCidrsMiddleware` registered on the FastAPI app so SSE streaming (`/run_sse`, `/a2a/app/`) is never buffered while enforcing `ALLOWED_CIDRS`.
- **[tests/unit/test_allowed_cidrs.py](../tests/unit/test_allowed_cidrs.py)**: Unit tests verifying wildcard `*`, CIDR ranges, `X-Forwarded-For` header parsing, and `403 Forbidden` rejections.
- **[deployment/terraform/single-project/network.tf](../deployment/terraform/single-project/network.tf)**, **[service.tf](../deployment/terraform/single-project/service.tf)**, and **[variables.tf](../deployment/terraform/single-project/variables.tf)**: Codifies `k8s-agent-prod-vpc`, `k8s-agent-egress-subnet`, `k8s-agent-router`, `k8s-agent-nat`, `ALLOWED_CIDRS`, and Cloud Run `vpc_access` (`ALL_TRAFFIC`).

Verify local suites and pre-deploy evaluations first:

```bash
uv run pytest tests/unit tests/test_*.py -v
unset GEMINI_API_KEY GOOGLE_API_KEY
uv run pytest tests/unit tests/integration -v
agents-cli eval run --config tests/eval/eval_config.yaml --region global --qps 2
```

---

## 3. Provisioning APIs, VPC, Cloud NAT & IAM Roles

Enable the required Cloud Run, Artifact Registry, and Cloud Build APIs:

```bash
gcloud services enable \
  run.googleapis.com \
  artifactregistry.googleapis.com \
  cloudbuild.googleapis.com \
  --project=k8s-investigation-agent-517622
```

Create the custom VPC, Private Google Access subnet, Cloud Router, and Cloud NAT gateway:

```bash
gcloud compute networks create k8s-agent-prod-vpc \
  --project=k8s-investigation-agent-517622 \
  --subnet-mode=custom

gcloud compute networks subnets create k8s-agent-egress-subnet \
  --project=k8s-investigation-agent-517622 \
  --region=us-east1 \
  --network=k8s-agent-prod-vpc \
  --range=10.10.0.0/24 \
  --enable-private-ip-google-access

gcloud compute routers create k8s-agent-router \
  --project=k8s-investigation-agent-517622 \
  --region=us-east1 \
  --network=k8s-agent-prod-vpc

gcloud compute routers nats create k8s-agent-nat \
  --project=k8s-investigation-agent-517622 \
  --region=us-east1 \
  --router=k8s-agent-router \
  --auto-allocate-nat-external-ips \
  --nat-all-subnet-ip-ranges
```

### Troubleshooting Note: `403 storage.objects.get` During Source Build

On projects where the default Compute Engine service account (`791057061769-compute@developer.gserviceaccount.com`) has no default `roles/editor` binding, `gcloud run deploy --source .` fails with `403: ... does not have storage.objects.get access` during Cloud Build, and the running container also needs Vertex AI, Logging, and Trace roles:

```bash
for role in \
  roles/cloudbuild.builds.builder \
  roles/aiplatform.user \
  roles/logging.logWriter \
  roles/cloudtrace.agent; do
  gcloud projects add-iam-policy-binding k8s-investigation-agent-517622 \
    --member="serviceAccount:791057061769-compute@developer.gserviceaccount.com" \
    --role="$role"
done
```

---

## 4. Deploying, Wiring Direct VPC Egress & Exposing Publicly (Demo)

Validate and deploy with `ALLOWED_CIDRS='*'`:

```bash
unset GEMINI_API_KEY GOOGLE_API_KEY
agents-cli deploy \
  --deployment-target cloud_run \
  --project k8s-investigation-agent-517622 \
  --dry-run

agents-cli deploy \
  --deployment-target cloud_run \
  --project k8s-investigation-agent-517622 \
  --env-vars ALLOWED_CIDRS='*'
```

Attach Direct VPC egress to `k8s-agent-prod-vpc` / `k8s-agent-egress-subnet` and grant public `roles/run.invoker` for the demo:

```bash
gcloud run services update k8s-investigator \
  --project=k8s-investigation-agent-517622 \
  --region=us-east1 \
  --network=k8s-agent-prod-vpc \
  --subnet=k8s-agent-egress-subnet \
  --vpc-egress=all-traffic \
  --ingress=all

gcloud run services add-iam-policy-binding k8s-investigator \
  --project=k8s-investigation-agent-517622 \
  --region=us-east1 \
  --member="allUsers" \
  --role="roles/run.invoker"
```

---

## 5. Verifying the Public Cloud Run Service

Live deployed service details:

- **Public Service URL**: `https://k8s-investigator-791057061769.us-east1.run.app` (also `https://k8s-investigator-xii7bnyluq-ue.a.run.app`)
- **Revision**: `k8s-investigator-00002-r5t`
- **Network Egress**: `k8s-agent-prod-vpc` / `k8s-agent-egress-subnet` (`all-traffic`), routed via `k8s-agent-router` + `k8s-agent-nat`
- **Ingress & IP Filter**: `ingress=all`, `ALLOWED_CIDRS=*`, `allUsers` granted `roles/run.invoker`

Test A2A agent card discovery and ADK SSE inference without authentication:

```bash
# Public A2A agent card
curl -sS https://k8s-investigator-791057061769.us-east1.run.app/a2a/app/.well-known/agent-card.json

# Public ADK SSE investigation
unset GEMINI_API_KEY GOOGLE_API_KEY
agents-cli run "Investigate these pasted logs:
2026-12-14T10:00:01Z INFO pod/billing-api Memory limit 256Mi, current RSS 255Mi
2026-12-14T10:00:02Z ERROR kernel Out of memory: Killed process 88 (java)
2026-12-14T10:00:03Z WARN kubelet Pod billing-api State: Terminated Reason: OOMKilled ExitCode: 137" \
  --url https://k8s-investigator-791057061769.us-east1.run.app \
  --mode adk
```

Verified output (`35s`, `exit code 0`, `Session: 160934af-661b-41a9-92a7-8d57366eec90`): returned `k8s_investigation_agent` agent card and full boxed `OOMKilled` investigation report.

![Public Cloud Run agents-cli run response with session continuity](images/17-cloud-run-public-cli-response.jpg)

You can also open the public ADK Web UI directly in your browser at `https://k8s-investigator-791057061769.us-east1.run.app/dev-ui/`:

![Public ADK Web UI live on Cloud Run](images/25-cloud-run-adk-web-ui.jpg)

---

## 6. Cloud Run Console Configuration & Observability Gallery

### Service Overview (`us-east1`)
Shows `k8s-investigator` active under Cloud Run Services in `us-east1`:

![Cloud Run Overview listing k8s-investigator service](images/18-cloud-run-overview.jpg)

### Containers, Ports, Resources & Environment Variables
Shows the Artifact Registry container image (`port: 8080`), `4 GiB` memory / `1` CPU allocation, `GOOGLE_CLOUD_LOCATION=global`, `ALLOWED_CIDRS=*`, `AGENT_VERSION=0.1.0`, and `APP_URL`:

![Cloud Run container settings and environment variables](images/24-cloud-run-containers-env.jpg)

### Networking: Ingress & Public HTTPS Endpoints
Shows **Ingress: All** (`Allow direct access to your service from the internet`) and both public HTTPS endpoints (`https://k8s-investigator-791057061769.us-east1.run.app` and `https://k8s-investigator-xii7bnyluq-ue.a.run.app`):

![Cloud Run ingress and HTTPS endpoint URLs](images/21-cloud-run-ingress-endpoints.jpg)

### Networking: Direct VPC Egress (`k8s-agent-prod-vpc`)
Shows outbound traffic routed directly (`Route all traffic to the VPC`) into `k8s-agent-prod-vpc` and `k8s-agent-egress-subnet` (backed by `k8s-agent-router` + `k8s-agent-nat`):

![Cloud Run Direct VPC egress into k8s-agent-prod-vpc and k8s-agent-egress-subnet](images/20-cloud-run-vpc-egress.jpg)

### Security & Public Demo IAM Binding
Shows IAM authentication enabled alongside the `allUsers` `roles/run.invoker` grant for public demo access, running with the Compute Engine default service account and Google-managed encryption:

![Cloud Run Security tab showing allUsers public invoker binding and service account](images/22-cloud-run-security-iam.jpg)

### Scaling, Instance-Based Billing & Concurrency
Shows auto-scaling (`0` to `10` instances), instance-based billing (`--no-cpu-throttling`), `300` second request timeout, and `8` concurrent requests per instance:

![Cloud Run scaling, concurrency, and instance-based billing settings](images/23-cloud-run-scaling-concurrency.jpg)

### Observability Metrics
Shows live `2xx` request count, request latencies, end-to-end latency breakdown, active container instance count, and billable instance time:

![Cloud Run Observability metrics dashboard](images/19-cloud-run-observability-metrics.jpg)

---

## 7. Locking Down Access After the Demo

For a full walkthrough covering IP whitelisting across all public endpoints (Cloud Run `ALLOWED_CIDRS` dual-stack IPv4/IPv6 and GKE `loadBalancerSourceRanges` + `ALLOWED_CIDRS`), see [public-endpoint-ip-whitelisting.md](public-endpoint-ip-whitelisting.md).

To restrict the service back to internal/corporate CIDRs and require IAM auth:

```bash
# Require CIDR allowlist at the app layer
gcloud run services update k8s-investigator \
  --project=k8s-investigation-agent-517622 \
  --region=us-east1 \
  --update-env-vars ALLOWED_CIDRS="10.0.0.0/8"

# Remove public unauthenticated access
gcloud run services remove-iam-policy-binding k8s-investigator \
  --project=k8s-investigation-agent-517622 \
  --region=us-east1 \
  --member="allUsers" \
  --role="roles/run.invoker"
```

---

## 8. Billing Usage & `$300` Credit Breakdown

Observed usage across local development, multi-turn synthesis, LLM-as-judge evaluations, Agent Runtime, and Cloud Run deployments on billing account `015B8D-7D23A5-80F8E3` (Dec 13 to Dec 14, 2026):

- **Remaining Trial Credit**: **`$287.22` / `$300.00`** (`96%` remaining, `$12.78` posted against credit so far).
- **Period Subtotal (Actual + Live Unposted)**: `$11.35` actual + `~$3.31` live = **`~$14.67`**.
- **Top Cost Drivers (SKU Breakdown)**:
  - Vertex AI Gemini 3.5 Flash (Input `$5.89`, Output `$4.01`, Input Caching `$1.46`) from evaluation runs and trace generation
  - Vertex AI Gemini 3.8 Flash (Input `~$1.78`, Output `~$1.43`, Input Caching `~$0.01`)
  - Cloud Run `us-east1` instance-based CPU (`~$0.06`) and memory (`~$0.03`)

![Welcome credit showing $287.22 remaining out of $300.00](images/26-billing-credits-remaining.jpg)

![Billing Reports summary showing $11.35 actual plus $3.31 live costs](images/27-billing-reports-summary.jpg)

![Live costs by SKU across Vertex AI Gemini 3.5/3.8 Flash and Cloud Run](images/28-billing-live-costs-by-sku.jpg)

---

## 9. Redeploying Cloud Run with GKE MCP + Vertex AI Memory Bank

After adding remote GKE MCP tools (`k8s-mcp-server`) and Vertex AI Memory Bank integration in [services.py](../app/app_utils/services.py) and [adk_agent.py](../src/k8s_investigator/adk_agent.py), Cloud Run needed a redeploy with the updated codebase and environment configuration (`revision k8s-investigator-00006-4m2`).

### Problems Encountered & Fixes

1. **Missing Secret Manager IAM permission on Cloud Run revision startup**:
   - *Symptom*: Passing `--secrets MCP_AUTH_TOKEN=k8s-mcp-auth-token:latest` failed deployment on `k8s-investigator-00005-rbd` with:
     `Permission denied on secret: projects/791057061769/secrets/k8s-mcp-auth-token/versions/latest for Revision service account 791057061769-compute@developer.gserviceaccount.com.`

   ![Cloud Run Console showing k8s-investigator-00005-rbd failing on k8s-mcp-auth-token permission denied](images/80-cloudrun-secret-permission-denied.png)

   - *Fix*: Grant `roles/secretmanager.secretAccessor` on `k8s-mcp-auth-token` to the Cloud Run service account before deploying:
     ```bash
     gcloud secrets add-iam-policy-binding k8s-mcp-auth-token \
       --project=k8s-investigation-agent-517622 \
       --member="serviceAccount:791057061769-compute@developer.gserviceaccount.com" \
       --role="roles/secretmanager.secretAccessor"
     ```

   ![Terminal granting Secret Manager Secret Accessor role and re-launching Cloud Run deploy](images/81-cloudrun-secret-iam-grant-redeploy.png)
2. **Multiple `--env-vars` flags overwriting each other in `agents-cli deploy`**:
   - *Symptom*: Passing separate `--env-vars` flags kept only the last flag in `gcloud run deploy --update-env-vars`.
   - *Fix*: Combine env vars in one comma-separated `--env-vars` flag (leave `ALLOWED_CIDRS` untouched so `gcloud` preserves your existing dual-stack allowlist):
     ```bash
     unset GEMINI_API_KEY GOOGLE_API_KEY && agents-cli deploy -d cloud_run \
       --project k8s-investigation-agent-517622 \
       --region us-east1 \
       --env-vars K8S_MCP_URL=http://34.138.104.226:8080/mcp,GOOGLE_CLOUD_AGENT_ENGINE_ID=8474216490734714880,GOOGLE_CLOUD_AGENT_ENGINE_LOCATION=us-east1 \
       --secrets MCP_AUTH_TOKEN=k8s-mcp-auth-token:latest \
       --no-confirm-project
     ```
3. **`agents-cli deploy -d cloud_run` strips `allUsers` invoker IAM (`--no-allow-unauthenticated`)**:
   - *Symptom*: `agents-cli deploy -d cloud_run` invokes `gcloud run deploy ... --no-allow-unauthenticated`, removing `allUsers` `roles/run.invoker` even when Layer 7 `ALLOWED_CIDRS` protects `/dev-ui/`.

   ![Cloud Run deploy completion, get-iam-policy without allUsers, and describe env verification](images/82-cloudrun-deploy-env-and-iam-check.png)

   - *Fix*: Restore `allUsers` `roles/run.invoker` after deployment while keeping `ALLOWED_CIDRS` (for example `IPv4/32` + `IPv6/64`) enforced inside FastAPI:
     ```bash
     gcloud run services add-iam-policy-binding k8s-investigator \
       --region=us-east1 \
       --project=k8s-investigation-agent-517622 \
       --member="allUsers" \
       --role="roles/run.invoker"
     ```

### Live E2E Verification (`k8s-investigator-00006-4m2`)

Tested live against `https://k8s-investigator-791057061769.us-east1.run.app`:
- **Agent Card**: `GET /a2a/app/.well-known/agent-card.json` returned **HTTP `200`**.
- **Session 1 (`4692477583080554496`, `userId="user"`)**: Queried `"what is the issue with nginx-777d77594-skscq in the default ns ?"` via `/run_sse`. Cloud Run connected to GKE `k8s-mcp-server` over Cloud NAT (`get_pod_details`, `get_k8s_events`, `fetch_pod_logs`), diagnosed `ImagePullBackOff` (`nginx123:abc` not found), and saved the finding to Vertex AI Memory Bank (`reasoningEngines/8474216490734714880`).
- **Session 2 (`290631159790960640`, `userId="user"`)**: Brand-new session called `load_memory` and immediately recalled the `ImagePullBackOff` / `nginx123:abc` root cause and `kubectl set image` remediation.

![Live Cloud Run verification hitting GKE MCP server and Vertex AI Memory Bank across two sessions](images/79-cloudrun-live-mcp-memory-verification.jpg)

![ADK Dev UI on redeployed Cloud Run using VertexAiSessionService session ID](images/83-cloudrun-dev-ui-redeployed-session.png)
