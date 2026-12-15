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
  --cluster-name k8s-agent-cluster \
  --env-vars ALLOWED_CIDRS='*'
```

*(Note: `agents-cli deploy` executes targeted `terraform apply -auto-approve` across the GKE cluster, VPC NAT, Artifact Registry, Workload Identity, and Kubernetes resources; always review the plan summary and confirm before applying.)*

---

## 4. Testing the Deployed GKE Agent

Forward port `8080` locally (for Internal LoadBalancer) and query with `agents-cli run`:

```bash
kubectl port-forward svc/k8s-investigator 8080:8080 -n k8s-investigator
agents-cli run --url http://localhost:8080 --mode adk "Investigate these pasted logs:
2026-12-14T10:00:01Z WARN kubelet Pod payments-api State: Terminated Reason: OOMKilled ExitCode: 137"
```
