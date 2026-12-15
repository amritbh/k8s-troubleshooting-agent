# Multi-Target Terraform Infrastructure (`agent_runtime`, `cloud_run`, `gke`)

This repository keeps Terraform configurations for all three `agents-cli` production deployment targets side-by-side so switching targets does not discard earlier infrastructure definitions:

- **[agent_runtime/](agent_runtime/)**: Managed Vertex AI Agent Runtime (`reasoning_engine`) infrastructure.
- **[cloud_run/](cloud_run/)**: Cloud Run service + custom VPC (`k8s-agent-prod-vpc`), Private Google Access subnet, Cloud NAT (`k8s-agent-nat`), Direct VPC egress, and `ALLOWED_CIDRS`.
- **[single-project/](single-project/)**: Active GKE Autopilot private cluster (`k8s-agent-cluster`), custom VPC (`k8s-investigator-network`), Cloud NAT, Artifact Registry, Workload Identity, HPA, PDB, and LoadBalancer Service (used directly by `agents-cli deploy -d gke`).

The unified container entrypoint in [app/fast_api_app.py](../../app/fast_api_app.py) serves ADK SSE (`/run_sse`), A2A (`/a2a/app/`), Reasoning Engine proxy routes (`/api/stream_reasoning_engine`), and `ALLOWED_CIDRS` middleware, so any target can be deployed directly:

```bash
# Managed Agent Runtime
unset GEMINI_API_KEY GOOGLE_API_KEY
agents-cli deploy -d agent_runtime --project k8s-investigation-agent-517622

# Cloud Run
unset GEMINI_API_KEY GOOGLE_API_KEY
agents-cli deploy -d cloud_run --project k8s-investigation-agent-517622 --env-vars ALLOWED_CIDRS='*'

# Private GKE Autopilot cluster
unset GEMINI_API_KEY GOOGLE_API_KEY
agents-cli deploy -d gke --project k8s-investigation-agent-517622 --cluster-name k8s-agent-cluster --env-vars ALLOWED_CIDRS='*'
```
