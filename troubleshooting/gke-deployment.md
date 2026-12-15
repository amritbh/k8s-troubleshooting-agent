# Deploying `k8s-investigator` to Google Kubernetes Engine (GKE)

This runbook covers configuring `gke` as the production deployment target with `agents-cli`, aligning Terraform with the private GKE Autopilot architecture, running pre-deploy checks, and rolling out `k8s-investigator`.

## 1. Proposed GKE Architecture

![Deploy to GKE architecture plan](images/29-gke-deployment-plan.jpg)

Terraform resources in [deployment/terraform/single-project/service.tf](../deployment/terraform/single-project/service.tf) provision:

1. **Custom VPC Network (`k8s-investigator-network`)**: Private GKE subnet (`10.0.0.0/20`), internal firewall rule (`k8s-investigator-allow-internal`), Cloud Router, and Cloud NAT (`k8s-investigator-nat`) so private nodes reach Google APIs and outbound registries without public node IPs.
2. **Private GKE Autopilot Cluster (`k8s-agent-cluster` in `us-east1`)**:
   - Enables Autopilot node auto-provisioning, private nodes (`enable_private_nodes = true`), and native VPC IP allocation.
   - Configures **Workload Identity** (`google_service_account_iam_member.workload_identity_binding` + `iam.gke.io/gcp-service-account` annotation on Kubernetes ServiceAccount `k8s-investigator`) so agent pods authenticate to Vertex AI / Gemini Enterprise without static service-account keys.
3. **Artifact Registry (`k8s-investigator` Docker repo) + Agent Pod Workload**:
   - Cloud Build builds [Dockerfile](../Dockerfile) and pushes the image to `us-east1-docker.pkg.dev/k8s-investigation-agent-517622/k8s-investigator/k8s-investigator:latest`.
   - Deploys `Deployment/k8s-investigator`, `HorizontalPodAutoscaler` (`minReplicas: 2`, `maxReplicas: 10`, CPU target `70%`), and `PodDisruptionBudget` (`minAvailable: 1`) in namespace `k8s-investigator`.
4. **LoadBalancer Service (`k8s-investigator:8080`)**:
   - Exposes port `8080` via a Kubernetes `LoadBalancer` service (defaulting to Internal LoadBalancer + `kubectl port-forward`, or external LB if the `Internal` annotation is removed), paired with `ALLOWED_CIDRS` middleware in [app/app_utils/network.py](../app/app_utils/network.py).

---

## 2. Multi-Target Setup & Pre-Deploy Verification

All three deployment targets (`agent_runtime`, `cloud_run`, and `gke`) are preserved together in this repository instead of replacing one another:

- [app/fast_api_app.py](../app/fast_api_app.py) includes ADK SSE, A2A, Reasoning Engine adapter routes (`app/app_utils/reasoning_engine_adapter.py`), and `ALLOWED_CIDRS` middleware (`app/app_utils/network.py`).
- [deployment/terraform/README.md](../deployment/terraform/README.md) keeps `agent_runtime/`, `cloud_run/`, and `single-project/` (`gke`) Terraform configs side-by-side, so you can deploy any target anytime with `agents-cli deploy -d <agent_runtime|cloud_run|gke>`.

Switch the manifest default to `gke` (keeping all three Terraform directories intact) and validate:

```bash
unset GEMINI_API_KEY GOOGLE_API_KEY
agents-cli scaffold enhance --deployment-target gke --cicd-runner skip -y --prefer-new
```

Validate Terraform configuration:

```bash
terraform -chdir=deployment/terraform/single-project init -input=false
terraform -chdir=deployment/terraform/single-project validate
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

Forward port `8080` locally (for the Internal LoadBalancer) and query with `agents-cli run` in A2A mode:

```bash
kubectl port-forward svc/k8s-investigator 8080:8080 -n k8s-investigator
agents-cli run --url http://localhost:8080 --mode a2a "Investigate these pasted logs:
2026-12-14T10:00:01Z ERROR kernel Out of memory: Killed process 88 (java) total-vm:2097152kB, anon-rss:1048576kB"
```
