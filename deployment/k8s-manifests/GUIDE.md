# Optional Reference Kubernetes YAML Manifests (Behind the Scenes of Terraform)

> **Important Note**: When you deploy with `agents-cli deploy -d gke` or `terraform apply` inside [deployment/terraform/gke/](../terraform/gke/), **Terraform already creates and manages all Kubernetes objects declaratively** via its `kubernetes` provider ([`service.tf`](../terraform/gke/service.tf) and [`mcp_server.tf`](../terraform/gke/mcp_server.tf)). **Do not apply these YAML files on top of a Terraform-managed cluster**, or Terraform and `kubectl` will fight over ownership.

This folder provides the **1-to-1 plain Kubernetes YAML equivalents** of what Terraform creates behind the scenes so Kubernetes learners can inspect every object directly (`Namespace`, `ServiceAccount`, `ClusterRole`, `ClusterRoleBinding`, `Secret`, `Deployment`, `Service`, `HorizontalPodAutoscaler`, and `PodDisruptionBudget`), or adapt them for manual `kubectl apply` onto a pre-existing cluster.

---

## Directory Layout

### 1. [`agent/`](agent/) (Mirrors [`deployment/terraform/gke/service.tf`](../terraform/gke/service.tf))

Optional GKE deployment target for the `k8s-investigator` agent workload:

| File | Kubernetes Resource(s) | Purpose |
| :--- | :--- | :--- |
| [00-namespace-sa.yaml](agent/00-namespace-sa.yaml) | `Namespace/k8s-investigator`, `ServiceAccount/k8s-investigator` | Isolates workload namespace and binds GKE Workload Identity (`iam.gke.io/gcp-service-account`). |
| [01-deployment.yaml](agent/01-deployment.yaml) | `Deployment/k8s-investigator` | Runs container image on port `8080`, Vertex AI / OTel env vars, `ALLOWED_CIDRS`, Autopilot resource requests/limits, TCP probes, and `preStop` sleep (`10s`) with `terminationGracePeriodSeconds: 600`. |
| [02-service.yaml](agent/02-service.yaml) | `Service/k8s-investigator` (`LoadBalancer`) | Exposes port `8080` with optional `loadBalancerSourceRanges` IP whitelisting and `externalTrafficPolicy: Local`. |
| [03-autoscaling-pdb.yaml](agent/03-autoscaling-pdb.yaml) | `HorizontalPodAutoscaler/k8s-investigator`, `PodDisruptionBudget/k8s-investigator` | Scales between `2` and `10` replicas at `70%` CPU utilization while keeping at least `1` pod available during disruptions. |

### 2. [`mcp-server/`](mcp-server/) (Mirrors [`deployment/terraform/gke/mcp_server.tf`](../terraform/gke/mcp_server.tf))

In-cluster remote MCP server exposing read-only Kubernetes investigation tools to Agent Runtime over SPIFFE OIDC impersonation:

| File | Kubernetes Resource(s) | Purpose |
| :--- | :--- | :--- |
| [00-namespace-sa.yaml](mcp-server/00-namespace-sa.yaml) | `Namespace/k8s-mcp`, `ServiceAccount/k8s-mcp-server` | Dedicated namespace and identity for `k8s-mcp-server` (zero direct cluster read RBAC on this SA once SPIFFE impersonation is enabled). |
| [01-rbac-spiffe.yaml](mcp-server/01-rbac-spiffe.yaml) | `ClusterRole/k8s-mcp-readonly`, `ClusterRoleBinding/k8s-mcp-readonly`, `ClusterRole/k8s-mcp-impersonator`, `ClusterRoleBinding/k8s-mcp-impersonator` | Grants read-only cluster verbs (`get`, `list`, `watch`) directly to the agent's **SPIFFE User ID**, and permits `k8s-mcp-server` SA solely to `impersonate` that SPIFFE User ID. |
| [02-secret-example.yaml](mcp-server/02-secret-example.yaml) | `Secret/k8s-mcp-auth` | Placeholder reference showing the `MCP_AUTH_TOKEN` Secret layout (mirrors `k8s-mcp-auth-token` in Secret Manager). |
| [03-deployment.yaml](mcp-server/03-deployment.yaml) | `Deployment/k8s-mcp-server` | Deploys `k8s-mcp-server:latest` with SPIFFE verification env vars (`ALLOWED_AGENT_SPIFFE_IDS`, `MCP_OIDC_AUDIENCES`) and `/healthz` HTTP probes. |
| [04-service.yaml](mcp-server/04-service.yaml) | `Service/k8s-mcp-server` (`LoadBalancer`) | Exposes MCP Streamable HTTP endpoint (`:8080/mcp`) with optional `loadBalancerSourceRanges` L4 allowlisting. |

---

## Optional Standalone `kubectl` Apply (For Pre-Existing Clusters Without Terraform)

If you already have a GKE cluster and want to inspect or apply these manifests manually instead of using Terraform:

1. Replace all `<...>` placeholders (`<GCP_PROJECT_ID>`, `<GCP_REGION>`, `<AGENT_SPIFFE_ID>`, `<ALLOWED_SOURCE_CIDR>`, `<REPLACE_WITH_MCP_AUTH_TOKEN>`, etc.).
2. Apply step-by-step:
   ```bash
   kubectl apply -f deployment/k8s-manifests/mcp-server/
   kubectl apply -f deployment/k8s-manifests/agent/
   ```
3. See [troubleshooting/gke-deployment.md](../../troubleshooting/gke-deployment.md) and [troubleshooting/spiffe-agent-identity.md](../../troubleshooting/spiffe-agent-identity.md) for the live Terraform-managed workflow.
