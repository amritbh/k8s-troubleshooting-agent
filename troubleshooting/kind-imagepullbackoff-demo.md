# Troubleshooting Test Scenario: ImagePullBackOff on a Local kind Cluster

This runbook walks through a live cluster troubleshooting test using a local `kind` cluster (`demo-cluster`) and a deliberately broken `nginx` deployment.

## Key Questions Answered

### Does this scenario require any code changes?
No. The agent already includes read-only Kubernetes tools in `src/k8s_investigator/k8s_tools.py` and `src/k8s_investigator/adk_agent.py` (`list_k8s_contexts`, `get_cluster_pods`, `get_pod_details`, `get_deployment_history`, `get_k8s_events`, `get_nodes_info`, `get_service_endpoints`, and `fetch_pod_logs`). You can point it at any reachable `kubectl` context without changing Python code.

### Is an LLM call required?
Yes. When running live cluster investigations through `agents-cli` (`app/agent.py`), Gemini (`gemini-3.8-flash` via Vertex AI or AI Studio) decides which read-only `kubectl` tools to call and synthesizes the collected evidence into a root-cause report.

The only non-LLM path in this repository today is `k8s-investigate --offline`, which runs deterministic pattern matching on static log files or piped `stdin` rather than querying live Kubernetes cluster APIs directly.

---

## Why We Use `kind` (Kubernetes in Docker)

`kind` runs a real local Kubernetes cluster (control plane, kubelet, scheduler, CoreDNS, and container runtime) inside Docker containers on your machine. It is useful for developing and testing this agent because:

- **Zero cloud cluster cost**: You get a full Kubernetes API server locally without provisioning GKE or EKS nodes.
- **Safe failure reproduction**: You can intentionally deploy broken images, memory limits, or RBAC rules (`ImagePullBackOff`, `OOMKilled`, `CrashLoopBackOff`) and watch the agent diagnose real cluster events and rollout history.
- **Fast reset**: Clusters spin up in under 30 seconds and tear down cleanly with a single delete command.

## Prerequisites and Installation

You need **Docker**, **`kind`**, and **`kubectl`** installed and running locally.

### 1. Docker
- **macOS / Windows**: Install and start [Docker Desktop](https://www.docker.com/products/docker-desktop/).
- **Linux**: Install and start Docker Engine (`sudo systemctl start docker`).

### 2. Install `kind` and `kubectl`

**macOS (Homebrew):**
```bash
brew install kind kubectl
```

**Linux (amd64):**
```bash
curl -Lo ./kind https://kind.sigs.k8s.io/dl/latest/kind-linux-amd64
chmod +x ./kind
sudo mv ./kind /usr/local/bin/kind

curl -LO "https://dl.k8s.io/release/$(curl -Ls https://dl.k8s.io/release/stable.txt)/bin/linux/amd64/kubectl"
chmod +x ./kubectl
sudo mv ./kubectl /usr/local/bin/kubectl
```

### 3. Verify Installation

```bash
docker info --format '{{.ServerVersion}}'
kind version
kubectl version --client
```

---

## Step 1: Create the Cluster and Broken Deployment

Create a local `kind` cluster named `demo-cluster` and deploy `nginx` with a nonexistent container image (`nginxabc:123`) so kubelet enters `ErrImagePull` and `ImagePullBackOff`:

```bash
kind create cluster --name=demo-cluster
kubectl --context kind-demo-cluster create deployment nginx --image=nginxabc:123
```

Wait 20 to 30 seconds for the node to finish booting and kubelet to attempt the image pull, then inspect the pod and cluster events:

```bash
kubectl --context kind-demo-cluster get pods -o wide
kubectl --context kind-demo-cluster get events --sort-by=.lastTimestamp | tail -n 8
```

![kind cluster setup and ImagePullBackOff pod events](images/01-kind-pod-imagepullbackoff.png)

Observed state:

- Pod `nginx-64567c87d6-cnkrz` in namespace `default` is `Pending` (`0/1 Ready`, `ImagePullBackOff`) on `demo-cluster-control-plane`.
- Kubelet logs `Failed to pull image "nginxabc:123"` with `pull access denied, repository does not exist or may require authorization: server message: insufficient_scope: authorization failed`.

---

## Step 2: Run the Live Agent Investigation

Unset any stale `GEMINI_API_KEY` or `GOOGLE_API_KEY` in your shell so `agents-cli` uses Vertex AI ADC configured in `app/.env`, then run the investigation prompt:

```bash
unset GEMINI_API_KEY GOOGLE_API_KEY
agents-cli run "Investigate failing pods in context kind-demo-cluster namespace default, including deployment history and events"
```

### Tool Calls Made by the Agent

![Live cluster investigation tool calls](images/02-agents-cli-tool-calls.png)

During the run, `k8s_investigation_agent` autonomously executed:

1. `list_k8s_contexts({})` to confirm the active `kind-demo-cluster` context.
2. `get_cluster_pods({"context": "kind-demo-cluster", "namespace": "default"})` to locate `nginx-64567c87d6-cnkrz` in `ImagePullBackOff`.
3. `get_pod_details(...)` to inspect container `nginxabc`, configured image `nginxabc:123`, and waiting state reason/message.
4. `get_deployment_history(...)` to confirm Deployment `nginx` is on revision `1` (`nginx-64567c87d6`, `replicas: 1`, `ready_replicas: 0`).
5. `get_k8s_events(...)` to collect the full event timeline (`FailedScheduling`, `Scheduled`, `Pulling`, `ErrImagePull`, `BackOff`, `ImagePullBackOff`).
6. `get_cluster_pods({"all_namespaces": true, ...})` to verify all 9 system pods in `kube-system` and `local-path-storage` are `Running`.
7. `fetch_pod_logs(...)` to confirm container logs are unavailable while the container is still waiting to pull its image.
8. `get_node_conditions(...)` to confirm `demo-cluster-control-plane` is `Ready` with no memory, disk, or PID pressure.

### Investigation Report Output

![Agent root-cause report and remediation steps](images/03-agents-cli-analysis-report.png)

---

## Step 3: Optional Rollout Fix and Revision Diff Check

To remediate the failing pod and test revision diffing with `get_deployment_history`, update the deployment to a valid image and inspect the rollout:

```bash
kubectl --context kind-demo-cluster set image deployment/nginx nginxabc=nginx:alpine -n default
kubectl --context kind-demo-cluster rollout status deployment/nginx -n default

# Check deployment history diff between revision 1 and revision 2
agents-cli run "Check deployment history for deployment nginx in context kind-demo-cluster namespace default"
```

---

## Step 4: Cleanup

Delete the local `kind` cluster when done:

```bash
kind delete cluster --name=demo-cluster
```
