# Deploying `k8s-investigator` to Google Kubernetes Engine (GKE)

This runbook covers configuring `gke` as the production deployment target with `agents-cli`, aligning Terraform with the private GKE Autopilot architecture, running pre-deploy checks, and rolling out `k8s-investigator`.

## 1. Proposed GKE Architecture

![Deploy to GKE architecture plan](images/29-gke-deployment-plan.jpg)

Terraform resources in [deployment/terraform/gke/service.tf](../deployment/terraform/gke/service.tf) provision:

1. **Custom VPC Network (`k8s-investigator-network`)**: Private GKE subnet (`10.0.0.0/20`), internal firewall rule (`k8s-investigator-allow-internal`), Cloud Router, and Cloud NAT (`k8s-investigator-nat`) so private nodes reach Google APIs and outbound registries without public node IPs.
2. **Private GKE Autopilot Cluster (`k8s-agent-cluster` in `us-east1`)**:
   - Enables Autopilot node auto-provisioning, private nodes (`enable_private_nodes = true`), and native VPC IP allocation.
   - Configures **Workload Identity** (`google_service_account_iam_member.workload_identity_binding` + `iam.gke.io/gcp-service-account` annotation on Kubernetes ServiceAccount `k8s-investigator`) so agent pods authenticate to Vertex AI / Gemini Enterprise without static service-account keys.
3. **Artifact Registry (`k8s-investigator` Docker repo) + Agent Pod Workload**:
   - Cloud Build builds [Dockerfile](../Dockerfile) and pushes the image to `us-east1-docker.pkg.dev/k8s-investigation-agent-517622/k8s-investigator/k8s-investigator:latest`.
   - Deploys `Deployment/k8s-investigator`, `HorizontalPodAutoscaler` (`minReplicas: 2`, `maxReplicas: 10`, CPU target `70%`), and `PodDisruptionBudget` (`minAvailable: 1`) in namespace `k8s-investigator`.
4. **LoadBalancer Service (`k8s-investigator:8080`)**:
   - Exposes port `8080` via a Kubernetes `LoadBalancer` service controlled by `var.internal_load_balancer` (defaults to `false` for a public External LoadBalancer IP reachable over the internet, or set `-var=internal_load_balancer=true` for a VPC-internal LoadBalancer), paired with `ALLOWED_CIDRS` middleware in [app/app_utils/network.py](../app/app_utils/network.py).

---

## 2. Multi-Target Setup & Pre-Deploy Verification

All three deployment targets (`agent_runtime`, `cloud_run`, and `gke`) are preserved together in this repository instead of replacing one another:

- [app/fast_api_app.py](../app/fast_api_app.py) includes ADK SSE, A2A, Reasoning Engine adapter routes (`app/app_utils/reasoning_engine_adapter.py`), and `ALLOWED_CIDRS` middleware (`app/app_utils/network.py`).
- [deployment/terraform/README.md](../deployment/terraform/README.md) keeps `agent_runtime/`, `cloud_run/`, and `gke/` Terraform configs side-by-side, so each target stays independent.

Switch the manifest default to `gke` (keeping all three Terraform directories intact) and validate:

```bash
unset GEMINI_API_KEY GOOGLE_API_KEY
agents-cli scaffold enhance --deployment-target gke --cicd-runner skip -y --prefer-new
```

Validate Terraform configuration:

```bash
terraform -chdir=deployment/terraform/gke init -input=false
terraform -chdir=deployment/terraform/gke validate
```

Run tests and evaluation:

```bash
uv run pytest tests/unit tests/test_*.py -v
unset GEMINI_API_KEY GOOGLE_API_KEY
uv run pytest tests/unit tests/integration -v
agents-cli eval run --config tests/eval/eval_config.yaml --region global --qps 2
```

---

## 3. Deploying to GKE (`k8s-agent-cluster`)

Validate prerequisites without mutating resources:

```bash
unset GEMINI_API_KEY GOOGLE_API_KEY
agents-cli deploy \
  --deployment-target gke \
  --project k8s-investigation-agent-517622 \
  --cluster-name k8s-agent-cluster \
  --dry-run
```

Deploy (provisions the 15 targeted Terraform resources, builds the container via Cloud Build, fetches `kubectl` credentials for `k8s-agent-cluster`, rolls out the image, injects env vars, and waits for rollout completion):

```bash
unset GEMINI_API_KEY GOOGLE_API_KEY
agents-cli deploy \
  --deployment-target gke \
  --project k8s-investigation-agent-517622 \
  --region us-east1 \
  --cluster-name k8s-agent-cluster \
  --env-vars ALLOWED_CIDRS='*' \
  --no-confirm-project
```

*(Note: `agents-cli deploy` executes targeted `terraform apply -auto-approve` across the GKE cluster, VPC NAT, Artifact Registry, Workload Identity, and Kubernetes resources; always review the plan summary and confirm before applying.)*

### Provisioning, Node Auto-Scaling, and Cloud Build Progress

When Terraform runs for the first time on an empty GKE Autopilot cluster, `kubernetes_service_v1.app` finishes first (roughly 1m30s) while `kubernetes_deployment_v1.app` waits for Autopilot to provision compute nodes:

![CLI deployment waiting while GKE Autopilot and Kubernetes Deployment finish provisioning](images/30-gke-deploy-running-cli.jpg)

In Google Cloud Console under **Kubernetes Engine > Clusters**, `k8s-agent-cluster` appears in `us-east1` with Autopilot management enabled (`goog-terraform-provisioned` label applied):

![Google Cloud Console showing healthy k8s-agent-cluster in us-east1](images/31-gke-cluster-overview.jpg)

While Autopilot spins up its first nodes, the initial pod (`k8s-investigator-64fdf8fd6d-dr655`) temporarily reports `PodUnschedulable` (`Cannot schedule pods: no nodes available to schedule pods`). This is normal GKE Autopilot behavior during cold start and clears automatically as soon as node capacity registers:

![Temporary PodUnschedulable notice while GKE Autopilot provisions initial node capacity](images/32-gke-autopilot-scaling-podunschedulable.jpg)

Once Terraform finishes all 34 resources (`cluster`, VPC NAT, Artifact Registry, Workload Identity, Namespace, ServiceAccount, Internal LB Service, Deployment, HPA, and PDB), `agents-cli` submits the container image build to Cloud Build (`2278eb2f-d47a-4b89-a13b-ea42e843f48d`) and pushes layers to `us-east1-docker.pkg.dev/k8s-investigation-agent-517622/k8s-investigator/k8s-investigator:latest`:

![Cloud Build 2278eb2f pushing Docker layers to Artifact Registry](images/33-gke-cloud-build-log.jpg)

Opening **Execution details** on Step 0 (`gcr.io/cloud-builders/gcb-internal`) confirms the exact `docker build --network cloudbuild --no-cache` invocation completed cleanly in 53.3 seconds:

![Cloud Build 2278eb2f execution details showing successful 53.3s docker build](images/34-gke-cloud-build-details.jpg)

---

## 4. Handling Missing `gke-gcloud-auth-plugin` and Rolling Out Updates

If `kubectl` is invoked locally without Google Cloud's Kubernetes auth plugin installed, `kubectl set image` fails after Cloud Build finishes:

```text
Unable to connect to the server: getting credentials: exec: executable gke-gcloud-auth-plugin not found
```

Install the plugin through the Google Cloud SDK and verify it is executable:

```bash
gcloud components install gke-gcloud-auth-plugin --quiet
gke-gcloud-auth-plugin --version
```

![CLI error from missing gke-gcloud-auth-plugin and installing it via gcloud components](images/35-gke-auth-plugin-fix.jpg)

Re-running the same `agents-cli deploy -d gke` command triggers a clean follow-up build (`5f14219b-c203-448d-97c4-b6c00fa3ce95`) visible in **Cloud Build > History**:

![Cloud Build history listing builds 5f14219b, 2278eb2f, and 1e035003](images/36-gke-cloud-build-history.jpg)

With Docker layers cached in Cloud Build (`Layer already exists` for base layers), build `5f14219b` completes Step 0 in 48 seconds and updates the Kubernetes Deployment image and environment variables (`GOOGLE_GENAI_USE_ENTERPRISE`, `GOOGLE_CLOUD_PROJECT`, `GOOGLE_CLOUD_LOCATION`, `ALLOWED_CIDRS`, `AGENT_VERSION`, `ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS`, and `APP_URL`):

![Cloud Build 5f14219b re-deploy completing in 48 seconds and pushing updated layers](images/37-gke-cloud-build-redeploy.jpg)

During the rolling update, GKE Workloads temporarily shows old replicas draining (`2 old replicas pending termination - Container k8s-investigator is waiting`) while Autopilot schedules and warms the replacement replica:

![GKE Workloads rolling update with old pods draining while new pods become ready](images/38-gke-workloads-rolling-update.jpg)

Once readiness probes pass, **Kubernetes Engine > Workloads** settles to `OK` with `2/2` pods running under `Autopilot-managed` nodes in namespace `k8s-investigator` on `k8s-agent-cluster`:

![GKE Workloads overview showing healthy k8s-investigator deployment with 2/2 pods](images/39-gke-workloads-healthy.jpg)

The CLI confirms `deployment "k8s-investigator" successfully rolled out` and prints the Internal LoadBalancer IP (`10.0.0.3`), which matches `kubectl get pods,svc,hpa,pdb -n k8s-investigator`:

![CLI output showing successful rollout and kubectl inspection of pods, service, HPA, and PDB](images/40-gke-deploy-complete-cli.png)

---

## 5. Testing the Deployed GKE Agent

When `internal_load_balancer = false` (default), query the public External LoadBalancer IP directly on port `8080`:

```bash
curl -sf http://35.229.127.108:8080/a2a/app/.well-known/agent-card.json
agents-cli run --url http://35.229.127.108:8080 --mode a2a "Investigate these pasted logs:
2026-12-14T10:00:01Z ERROR kernel Out of memory: Killed process 88 (java) total-vm:2097152kB, anon-rss:1048576kB"
```

If you set `-var=internal_load_balancer=true` for a VPC-internal LoadBalancer (`10.0.0.3`), forward port `8080` locally first:

```bash
kubectl port-forward svc/k8s-investigator 8080:8080 -n k8s-investigator
agents-cli run --url http://localhost:8080 --mode a2a "Investigate these pasted logs:
2026-12-14T10:00:01Z ERROR kernel Out of memory: Killed process 88 (java) total-vm:2097152kB, anon-rss:1048576kB"
```

---

## 6. GKE Console Overview, Scaling, Revision History & Observability

### Deployment Overview & Managed Pods

In **Kubernetes Engine > Workloads > Deployment details > Overview**, `k8s-investigator` shows healthy CPU, Memory, and Disk charts, `2 updated, 2 ready, 2 available`, Revision 3 active, and `Horizontal Pod Autoscaler: OK`:

![Deployment overview showing CPU, memory, and disk usage for k8s-investigator](images/41-gke-deployment-overview.jpg)

Scrolling down on the **Overview** tab shows Active Revision 3 (`k8s-investigator-7d4cf667dd`, `2/2` running `us-east1-docker.pkg.dev/k8s-investigation-agent-517622/k8s-investigator/k8s-investigator:latest`) and the two running pods (`qwmm5` and `g645z`) with zero restarts:

![Active revision 3 and managed pods running with zero restarts](images/42-gke-deployment-managed-pods.jpg)

### Deployment Details & Autopilot Resource Adjustment

The **Details** tab displays Autopilot's admission webhook adjustment (`autopilot.gke.io/resource-adjustment`), automatically enforcing matching ephemeral storage (`1Gi`), memory requests/limits (`1Gi` / `2Gi`), CPU (`500m` request / `1` limit), and rolling update policy (`Max unavailable: 25%, Max surge: 25%`):

![Deployment details tab showing Autopilot resource adjustment annotations and update strategy](images/43-gke-deployment-details-annotations.jpg)

### Autoscaling (HPA)

Under **Scaling**, `HorizontalPodAutoscaler` (`k8s-investigator`) maintains `2` to `10` replicas targeting `70%` CPU utilization (showing `0.73%` CPU and `35.65%` memory utilization at idle):

![Deployment scaling tab displaying active HPA with 2 to 10 replicas and 70 percent CPU target](images/44-gke-deployment-scaling-hpa.jpg)

### Revision History & Kubernetes Events

**Revision history** captures all three rollout revisions: Revision 1 (initial Terraform placeholder container `us-docker.pkg.dev/cloudrun/container/hello`), Revision 2 (pushed agent image), and Revision 3 (updated runtime env vars including `ALLOWED_CIDRS='*'`):

![Deployment revision history showing revisions 1, 2, and 3](images/45-gke-deployment-revision-history.jpg)

The **Events** tab records internal load balancer Network Endpoint Group (NEG) attachment (`Attach 1 network endpoint(s)`), `SyncLoadBalancerSuccessful`, and ReplicaSet scaling transitions as each revision rolled out:

![Deployment events recording load balancer sync, NEG attachment, and ReplicaSet scaling](images/46-gke-deployment-events.jpg)

### Workload & Cluster Observability + Cost Optimization

The **Observability** tab tracks per-pod CPU Request %, Memory Request %, and Container Restarts (`0`), alongside sidebar views for AI Agent metrics and OpenTelemetry agent traces:

![Deployment observability tab showing pod CPU, memory, and zero container restarts](images/47-gke-deployment-observability.jpg)

At the cluster level (**Kubernetes clusters > Observability**), `k8s-agent-cluster` reports aggregate cluster CPU/memory request usage, `0` restarts, and Managed Prometheus sample ingestion rates:

![Cluster observability showing k8s-agent-cluster CPU, memory, and Managed Prometheus ingestion](images/48-gke-cluster-observability.jpg)

Under **Kubernetes clusters > Cost Optimization**, Google Cloud highlights cluster utilization and billing report links (note: GKE cost allocation breakdown applies to Standard clusters; Autopilot already bills directly per pod resource request):

![Cluster cost optimization tab with link to Billing reports](images/49-gke-cluster-cost-optimization.jpg)

---

## 7. Exposing the Service via Public External LoadBalancer (`35.229.127.108:8080`)

To let external clients reach the GKE agent directly without `kubectl port-forward`, [variables.tf](../deployment/terraform/gke/variables.tf) and [service.tf](../deployment/terraform/gke/service.tf) expose `var.internal_load_balancer` (default `false`), removing `"cloud.google.com/load-balancer-type" = "Internal"` from `kubernetes_service_v1.app`.

Before applying, `agents-cli deploy -d gke --dry-run` validates all 12 GCP APIs, cluster access, and IAM/ADC permissions, and `terraform plan` confirms an in-place update (`Plan: 0 to add, 1 to change, 0 to destroy`):

![Dry-run validation checking APIs, cluster access, and IAM permissions](images/50-gke-external-lb-dryrun.jpg)

The pre-deploy Terraform plan summary and evaluation scorecard (all 3 eval cases scoring `5.0/5` across all 3 metrics) are reviewed before applying:

![Terraform plan summary and pre-deploy evaluation scores awaiting confirmation](images/51-gke-external-lb-plan-summary.jpg)

Applying and re-deploying (`agents-cli deploy -d gke ...`) modifies `kubernetes_service_v1.app` in-place, triggers Cloud Build `06da49ea-3dae-4f08-9050-481590994aac`, transitions `svc/k8s-investigator` to external IP `35.229.127.108:8080`, injects `APP_URL=http://35.229.127.108:8080`, and rolls out pods `k8s-investigator-5b6bc96788-4kxvr` and `k8s-investigator-5b6bc96788-mv2xh`:

![Terraform applying External LoadBalancer update and rolling out deployment](images/52-gke-external-lb-terraform-apply.jpg)

In **Kubernetes Engine > Workloads > Replica Set details**, Revision 5 (`k8s-investigator-5b6bc96788`) shows `2 current / 2 desired` pods with **Exposing services** pointing to `Load balancer 35.229.127.108:8080`:

![GKE ReplicaSet details showing 2 running pods exposed via external LoadBalancer 35.229.127.108:8080](images/53-gke-replicaset-external-lb.jpg)

Under **Network Services > Load balancing**, Google Cloud provisions Target-pool Network Load Balancer `a334b4db488bd42e4b12420bdfc3d466` in `us-east1` with Frontend `TCP IPv4 35.229.127.108:8080` and healthy Autopilot node backends across `us-east1-c` and `us-east1-b`:

![Google Cloud Network Load Balancer details showing frontend 35.229.127.108:8080 and healthy node backends](images/54-gcp-network-lb-details.jpg)

Running `kubectl get svc,pods -n k8s-investigator`, fetching the public A2A AgentCard, and querying `agents-cli run --url http://35.229.127.108:8080 --mode a2a` confirms public end-to-end inference without `kubectl port-forward`:

```bash
kubectl get svc,pods -n k8s-investigator
# service/k8s-investigator   LoadBalancer   34.118.225.113   35.229.127.108   8080:31911/TCP

curl -sf http://35.229.127.108:8080/a2a/app/.well-known/agent-card.json
# {"name":"k8s_investigation_agent", ... "url":"http://35.229.127.108:8080/a2a/app" ...}
```

![CLI rollout completion, kubectl external IP check, and live A2A query over public IP](images/55-gke-external-lb-cli-test.jpg)

![Summary of External LoadBalancer build, APP_URL injection, and live A2A verification](images/56-gke-external-lb-verification-summary.jpg)

Opening `http://35.229.127.108:8080/dev-ui/` in a browser loads the ADK Web UI directly over the External LoadBalancer, ready for interactive Kubernetes cluster and log investigations:

![Live ADK Web UI reachable directly at http://35.229.127.108:8080/dev-ui/](images/57-gke-adk-dev-ui-public.jpg)

---

## 8. Locking Down Public Endpoints to Your IP Only

When exposing GKE or Cloud Run publicly, restrict access at both Layer 4 (GCP LoadBalancer firewall) and Layer 7 (`ALLOWED_CIDRS` middleware) without committing your personal IP to git (`*.auto.tfvars` is ignored in `.gitignore`):

```bash
export MY_IPV4="$(curl -sS -4 https://checkip.amazonaws.com)"
export MY_IPV6="$(curl -sS -6 --max-time 3 https://api64.ipify.org 2>/dev/null || true)"
```

### 1. GKE LoadBalancer (L4 Firewall + L7 Middleware)

Setting `load_balancer_source_ranges` in [deployment/terraform/gke/service.tf](../deployment/terraform/gke/service.tf) configures the GCP L4 firewall rule for the LoadBalancer and automatically switches `external_traffic_policy` from `Cluster` to `Local` so kube-proxy preserves the true client source IP all the way to the FastAPI pods:

```bash
cat <<EOF > deployment/terraform/gke/local.auto.tfvars
load_balancer_source_ranges = ["${MY_IPV4}/32"]
allowed_cidrs               = "${MY_IPV4}/32,127.0.0.1/32"
EOF

terraform -chdir=deployment/terraform/gke apply -auto-approve \
  -var="project_id=<your-gcp-project-id>" \
  -target=kubernetes_service_v1.app

kubectl set env deployment/k8s-investigator \
  "ALLOWED_CIDRS=${MY_IPV4}/32,127.0.0.1/32" -n k8s-investigator
```

*(Note: `127.0.0.1/32` keeps `kubectl port-forward` working while blocking all external IPs other than `${MY_IPV4}/32`.)*

### 2. Cloud Run (L7 CIDR Middleware)

Restrict the public Cloud Run URL (`ALLOWED_CIDRS`) to your IPv4 (and IPv6 if your client connects dual-stack; Cloud Run sets `X-Forwarded-For` to the client's IP):

```bash
CIDR_LIST="${MY_IPV4}/32${MY_IPV6:+,${MY_IPV6}/128}"
gcloud run services update k8s-investigator \
  --region=us-east1 \
  --project="<your-gcp-project-id>" \
  --update-env-vars="^@^ALLOWED_CIDRS=${CIDR_LIST}"
```

### 3. Agent Runtime (IAM Only)

Managed Agent Runtime (`reasoningEngines`) is not exposed on an unauthenticated public URL and requires a valid Google Cloud IAM OAuth token (`Authorization: Bearer ...`).
