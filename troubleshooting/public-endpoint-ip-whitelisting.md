# Locking Down Public Agent Endpoints by IP Allowlist

When `k8s-investigator` is exposed publicly on GKE LoadBalancer or Cloud Run for demos or remote troubleshooting, you can restrict access to only your own public IP without committing personal IP addresses to GitHub.

## 1. Defense-in-Depth Architecture

| Deployment Target | Layer 4 Control | Layer 7 Control | Client IP Preservation |
| --- | --- | --- | --- |
| **GKE (`k8s-agent-cluster`)** | `spec.loadBalancerSourceRanges` (`k8s-fw-...` allow + `0.0.0.0/0` deny rules) | `ALLOWED_CIDRS` in [app/app_utils/network.py](../app/app_utils/network.py) | `externalTrafficPolicy = "Local"` skips kube-proxy SNAT so pods see real client IP |
| **Cloud Run (`k8s-investigator`)** | Managed Google Frontend (or `--ingress=internal` / IAP) | `ALLOWED_CIDRS` (`X-Forwarded-For` first hop, dual-stack IPv4 + IPv6) | Cloud Run populates `X-Forwarded-For` automatically |
| **Agent Runtime (`reasoningEngines`)** | Private to Google Cloud API | Google Cloud IAM (`Authorization: Bearer <OAuth token>`) | Not publicly exposed without IAM |

### Why `externalTrafficPolicy = "Local"` Matters on GKE

By default, Kubernetes Services use `externalTrafficPolicy: Cluster`, which causes `kube-proxy` to SNAT incoming traffic to a cluster node IP (`10.x.x.x`). With SNAT enabled, Layer 7 `ALLOWED_CIDRS` middleware would see the node IP instead of your client IP and return `403 Forbidden`. Setting `load_balancer_source_ranges` in [deployment/terraform/gke/service.tf](../deployment/terraform/gke/service.tf) automatically switches `external_traffic_policy` to `"Local"` so both the GCP firewall and the FastAPI middleware enforce your real IP.

---

## 2. Keeping Personal IPs Out of Git

[.gitignore](../.gitignore) ignores `*.auto.tfvars` and `*.local.tfvars`, letting each operator store their local allowlist in `deployment/terraform/gke/local.auto.tfvars` while keeping [deployment/terraform/gke/variables.tf](../deployment/terraform/gke/variables.tf) generic (`default = []` and `default = "*"`).

Detect your current egress IPv4 and IPv6 addresses:

```bash
export MY_IPV4="$(curl -sS -4 https://checkip.amazonaws.com)"
export MY_IPV6="$(curl -sS -6 --max-time 3 https://api64.ipify.org 2>/dev/null || true)"
```

---

## 3. Applying the Allowlist Across GCP Resources

### GKE LoadBalancer (`http://<EXTERNAL-IP>:8080`)

Write the gitignored `local.auto.tfvars`, apply `kubernetes_service_v1.app` via Terraform, and update `ALLOWED_CIDRS` on the Deployment (including `127.0.0.1/32` so `kubectl port-forward` still works):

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

*(Using `-target=kubernetes_service_v1.app` + `kubectl set env` preserves the runtime `APP_URL` and `AGENT_VERSION` env vars injected by `agents-cli deploy -d gke`.)*

### Cloud Run (`https://k8s-investigator-...us-east1.run.app`)

Cloud Run accepts both IPv4 and IPv6 connections. If your OS uses IPv6 privacy extensions (for example macOS rotating the lower 64 interface bits daily), whitelist your ISP IPv6 `/64` network prefix instead of a single ephemeral `/128` host address so you do not get locked out on rotation. Store the list in gitignored `deployment/terraform/cloud_run/local.auto.tfvars`:

```bash
IPV6_PREFIX="$(python3 -c '
import ipaddress, os
ip = os.environ.get("MY_IPV6", "").strip()
print(str(ipaddress.ip_network(f"{ip}/64", strict=False)) if ip else "")
')"
CIDR_LIST="${MY_IPV4}/32${IPV6_PREFIX:+,${IPV6_PREFIX}}"
cat <<EOF > deployment/terraform/cloud_run/local.auto.tfvars
allowed_cidrs = "${CIDR_LIST}"
EOF

gcloud run services update k8s-investigator \
  --region=us-east1 \
  --project="<your-gcp-project-id>" \
  --update-env-vars="^@^ALLOWED_CIDRS=${CIDR_LIST}"
```

---

## 4. Verification & Artifact Registry Inspection

Verify the Kubernetes Service settings, GCP firewall allow/deny rules, and live HTTP 200 responses from your allowlisted IP:

```bash
kubectl get svc k8s-investigator -n k8s-investigator \
  -o jsonpath='{.spec.loadBalancerSourceRanges}{" externalTrafficPolicy="}{.spec.externalTrafficPolicy}{"\n"}'

gcloud compute firewall-rules list \
  --filter="name~k8s-fw-" \
  --project="<your-gcp-project-id>" \
  --format="table(name,sourceRanges,allowed)"

curl -sS -o /dev/null -w "GKE HTTP %{http_code}\n" \
  http://<GKE_EXTERNAL_IP>:8080/a2a/app/.well-known/agent-card.json

curl -sS -o /dev/null -w "Cloud Run HTTP %{http_code}\n" \
  https://<CLOUD_RUN_URL>/a2a/app/.well-known/agent-card.json
```

Summary of applied GKE L4 firewall rules, GKE `ALLOWED_CIDRS`, Cloud Run dual-stack `ALLOWED_CIDRS`, Agent Runtime IAM posture, and live verification:

![CLI summary of IP whitelisting changes applied across GKE, Cloud Run, and Agent Runtime](images/58-ip-whitelisting-cli-summary.jpg)

In **Google Cloud > Artifact Registry > Repositories**, both Docker repositories deployed across targets are visible in `us-east1 (South Carolina)`: `cloud-run-source-deploy` (Cloud Run source builds) and `k8s-investigator` (`goog-terraform-provisioned: true` for GKE):

![Artifact Registry repositories showing cloud-run-source-deploy and k8s-investigator in us-east1](images/59-artifact-registry-repositories.jpg)

Selecting `k8s-investigator` lists the pushed container image digests (`307.7 MB` virtual size) built during the GKE rollouts, with `8c84dc6f406d` tagged `latest`:

![Artifact Registry package versions showing Docker image digests and latest tag](images/60-artifact-registry-image-digests.jpg)

Opening digest `sha256:8c84dc6f406dbdbdd2d067c229ed7fa500c165fdf5a2224bc930495cbc752f87` confirms the Docker manifest media type, repository (`k8s-investigator`), virtual size (`307.7 MB`), build timestamp (`Dec 14, 2026, 5:22:21 PM`), and `latest` tag currently running in GKE pods:

![Artifact Registry digest overview for latest k8s-investigator Docker image](images/61-artifact-registry-latest-digest-overview.jpg)

---

## 5. Troubleshooting: IPv6 Privacy Address Rotation (`403 Forbidden`)

### Problem

Opening Cloud Run (`/dev-ui/?app=app`) returned:

```json
{
  "detail": "Forbidden: client IP outside ALLOWED_CIDRS",
  "client_ip": "2601:1c0:847e:e38f:f980:8ce7:40dd:1946"
}
```

macOS IPv6 privacy extensions rotated the lower 64 bits of the client address (within the same `/64` ISP prefix), so an earlier `/128` IPv6 allowlist entry no longer matched.

![Cloud Run returning 403 Forbidden after IPv6 privacy address rotation](images/77-cloudrun-ipv6-403-allowed-cidrs.png)

### Solution

Replace the ephemeral IPv6 `/128` host entry with the `/64` network prefix in gitignored `deployment/terraform/cloud_run/local.auto.tfvars` and `ALLOWED_CIDRS` on Cloud Run (`^@^` delimiter preserves commas in `ALLOWED_CIDRS` during `gcloud run services update`), then verify `/dev-ui/` and `/a2a/app/.well-known/agent-card.json` return HTTP `200`:

```bash
MY_IPV4="$(curl -sS -4 https://checkip.amazonaws.com)"
CIDR_LIST="${MY_IPV4}/32,2601:1c0:847e:e38f::/64"

gcloud run services update k8s-investigator \
  --region=us-east1 \
  --project=k8s-investigation-agent-517622 \
  --update-env-vars="^@^ALLOWED_CIDRS=${CIDR_LIST}"
```

![Cloud Run ADK Dev UI loading cleanly after allowing IPv6 /64 prefix](images/78-cloudrun-dev-ui-after-ipv6-cidr-fix.jpg)
