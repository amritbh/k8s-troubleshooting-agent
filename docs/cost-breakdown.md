# Project Cost Breakdown & Google Cloud Budget Planning Guide

This repository was built and tested inside a **dedicated Google Cloud Free Trial billing account (`$300` promotional credits, single project `k8s-investigation-agent-517622` in `us-east1`)** used exclusively for `k8s-troubleshooting-agent`. The numbers below give developers and platform engineers a realistic reference for planning budgets before replicating the full multi-target architecture.

---

## 1. Real Billing Snapshot (Full Build Through Pillars 1 to 4)

The numbers below come directly from **Google Cloud Billing -> Reports -> Cost breakdown** (through Pillar 3) and the **Billing Reports FinOps summary** (`Dec 1 to 16, 2026`, through Pillar 4): local `kind` testing, multi-target deployments (**Agent Runtime**, **Cloud Run**, **GKE Autopilot**), in-cluster **GKE MCP Server**, **Vertex AI Memory Bank**, **SPIFFE Agent Identity**, **Agent Gateway (`AGENT_TO_ANYWHERE`)**, **OpenTelemetry / GCS / Monitoring**, and repeated `agents-cli eval run` / Playground runs.

![Google Cloud Billing Cost Breakdown for k8s-troubleshooting-agent](images/09-gcp-billing-cost-breakdown.png)

### 1.1 Credits & Out-of-Pocket Summary (Through Pillar 3 Snapshot)

| Billing Line Item | Effective Rate | Amount | Notes |
| :--- | :---: | :---: | :--- |
| **Usage cost (gross list charges)** | 100.00% | **`$31.09`** | Covers `1` project (`k8s-investigation-agent-517622`), `13` services, `84` SKUs |
| **Spending-based discounts** | -28.76% | **`-$8.94`** | Automatic Google Cloud usage/free-tier discounts |
| **Net charge applied to trial credits** | 71.24% | **`$22.15`** | Actual credit drawn against the `$300` Free Trial allowance |
| **Promotional credits (`$300` Free Trial)** | -71.24% | **`-$22.15`** | Deducted from promotional trial credits |
| **Total billed out of pocket** | -100.00% | **`$0.00`** | Zero card charge while Free Trial credits remain |

- **Remaining `$300` Free Trial Credit (at Pillar 3 snapshot after `$22.15` used)**: **`~$277.85`** (**`~92.6%`** remaining).

### 1.2 Latest Service-Level FinOps Breakdown (Dec 1 to 16, 2026, Through Pillar 4)

From **Billing -> Reports** (gross pre-credit report, `credits=NONE`) after completing Pillar 4 telemetry, GCS prompt archival, and Monitoring alerts:

| Service / Category | Gross Amount | Share of Total | Breakdown Highlights |
| :--- | :---: | :---: | :--- |
| **Vertex AI** | **`$19.57`** | ~61.6% | Largest nominal driver (`+$11.76` / `60%` from Gemini Flash inference across evals & live queries + Agent Engine runtime/Memory Bank) |
| **Cloud Run** | **`$0.72`** | ~2.3% | `Services CPU (Instance-based billing)` in `us-east1` (`$0.50` / `69%`) |
| **All Other Services** *(GKE Autopilot, LoadBalancers, Cloud NAT, Storage, Logging/Trace, Artifact Registry, etc.)* | **`$11.49`** | ~36.2% | Remaining infrastructure, networking & observability charges before spending-based discounts and credits |
| **Total Gross Usage (`Dec 1 to 16, 2026`)** | **`$31.78`** | **100%** | Only **`+$0.69`** added across all Pillar 4 observability & governance testing |

- **Takeaway**: Building, testing, evaluating, and securing the full 4-pillar architecture cost **`$31.78` gross** (**`<$23` net** after spending-based discounts, **`$0.00` out of pocket** inside the `$300` promotional credits).

---

## 2. Where Costs Come From: Always-On vs. Pay-Per-Use Resources

To understand what burns credits continuously versus only when you test, group the project's `us-east1` resources into two buckets:

### A. Continuous 24/7 Infrastructure (Main Ongoing Cost Driver)

These resources accrue hourly charges whenever left provisioned, even when nobody queries the agent:

1. **GKE Autopilot Cluster (`k8s-agent-cluster`, `us-east1`)**:
   - **Pod resource requests**: Autopilot bills for non-system pod vCPU, RAM, and ephemeral storage requests while pods exist (in this repo: `k8s-mcp/k8s-mcp-server`, optional Day 5 `k8s-investigator/k8s-investigator` replicas, and any demo faulty pods such as `default/nginx`).
   - **Cluster management fee**: `$0.10/hour` (~`$2.40/day`) for standard Autopilot clusters beyond Google Cloud's Free Tier credit (the Free Tier covers one Autopilot or Zonal cluster per billing account up to `$74.40/month`).
2. **External LoadBalancers & Cloud NAT (`us-east1`)**:
   - **External Forwarding Rules**: Each `LoadBalancer` service (`k8s-mcp-server` LB `34.138.104.226`, plus optional GKE `k8s-investigator` LB `35.229.127.108`) incurs 24/7 base hourly forwarding-rule charges plus data processed.
   - **Cloud NAT + External IP (`k8s-agent-router`, `k8s-investigator-router`)**: Hourly NAT gateway + in-use IP charges for private cluster / serverless VPC egress.
3. **Agent Gateway (`k8s-investigator-gateway`, `AGENT_TO_ANYWHERE`, `us-east1`)**:
   - Provisioned Google-managed egress proxy infrastructure; monitor its SKU line items in **Billing -> Reports** grouped by **SKU** when left up long-term.

### B. Scale-to-Zero / Usage-Based Resources (`$0` Compute When Idle)

These components cost almost nothing while idle and scale with active invocations:

1. **Vertex AI Agent Runtime (`k8s-investigator`, `minInstances: 0, maxInstances: 10`)**:
   - Scales down to `0` instances when idle; charges apply during active `:streamQuery` / Playground sessions, container builds/updates, and **Gemini model tokens** (`gemini-3.8-flash`) + **Vertex AI Memory Bank** calls.
2. **Cloud Run (`k8s-investigator`, `us-east1`)**:
   - Request-based serverless pricing (`$0` compute when no HTTP requests arrive).
3. **Artifact Registry & Cloud Storage**:
   - Holds container images (`~1.78 GB` total across `cloud-run-source-deploy` and `k8s-investigator`) and build/log buckets (pennies per month).
4. **Cloud Build, Secret Manager & Observability (`Cloud Trace`, `Cloud Logging`, `Cloud Monitoring`)**:
   - Minimal usage during builds, `agents-cli eval run`, and investigation traces.

---

## 3. Budget Planning Estimates by Usage Profile

Because actual daily cost depends on active workloads, evaluation frequency, and whether GKE stays running 24/7, use these rough ranges alongside **Billing -> Reports**:

| Usage Profile | What Stays Running | Estimated Credit / Cost Impact | Notes |
| :--- | :--- | :--- | :--- |
| **1. Local-Only Development** | `kind` cluster, `--offline` CLI, local `adk` | **`$0/month`** (or tiny Gemini API token usage) | No GKE, LB, NAT, or Gateway charges |
| **2. Guided Workshop / Tutorial Build** | Build Pillars 1 to 4 over a few days, then run teardown | **`~$20 to $35` total trial credit** (**`$0`** out of pocket) | Matches our observed **`$22.15`** net (`$31.09` gross) |
| **3. Always-On Sandbox Left Idle 24/7** | GKE Autopilot pods + 2 LBs + Cloud NAT + Agent Gateway running continuously | **Roughly `~$3 to $6/day`** (`~$90 to $180/month`, estimate only) | Check **Billing -> Reports -> Group by Service/SKU** after 24h for exact Agent Gateway + GKE SKU totals |

> **Important Free Trial Reminder**: Google Cloud's `$300` Free Trial credit expires after **90 days** or when `$300` is consumed, whichever comes first. Even at light daily burn, clean up GKE/networking resources when you are not actively demonstrating the project.

---

## 4. How to Keep Ongoing Spend Near Zero Without Losing Your Setup

1. **Scale Down Unused GKE Agent Replicas When Using Agent Runtime**:
   Your active agent target for Chapters 6 to 9 is **Agent Runtime** (which scales to `0` when idle). Leaving the Day 5 GKE `k8s-investigator` deployment running adds 2 idle pods plus an extra LoadBalancer 24/7:
   ```bash
   kubectl scale deployment/k8s-investigator -n k8s-investigator --replicas=0
   ```
2. **Delete Temporary Faulty / Demo Test Fixtures**:
   ```bash
   kubectl set env deployment/k8s-mcp-server -n k8s-mcp MCP_ENABLE_GOVERNED_DEMO_TOOLS-
   kubectl delete secret payments-api-secret -n default --ignore-not-found
   kubectl delete deployment nginx -n default --ignore-not-found
   ```
3. **Full Teardown When Finished Testing**:
   Follow the cleanup sections in:
   - [troubleshooting/gke-deployment.md](../troubleshooting/gke-deployment.md) (removes GKE Autopilot cluster, LoadBalancers, NAT, VPC)
   - [troubleshooting/cloud-run-deployment.md](../troubleshooting/cloud-run-deployment.md)
   - [troubleshooting/agent-runtime-deployment.md](../troubleshooting/agent-runtime-deployment.md)
   - `terraform -chdir=deployment/terraform/agent_runtime destroy -var-file=vars/env.tfvars` (removes Agent Gateway & `AuthzPolicy` resources)

---

## 5. Recommended Billing & Cost Guardrails

Combine **Google Cloud Billing Budgets** (account-wide financial safety net) with **Cloud Monitoring Token/Duration Alerts** (per-investigation guardrail configured in [troubleshooting/observability-and-governance.md](../troubleshooting/observability-and-governance.md)):

1. **Account-Level Billing Budget (`https://console.cloud.google.com/billing`)**:
   - Open **Billing -> Budgets & caps -> Create budget**.
   - Target project `k8s-investigation-agent-517622` (or your full billing account) with a monthly budget (for example `$25` or `$50`) and email alerts at **50%**, **90%**, and **100%** of budget.
2. **Detailed Service / SKU Visibility**:
   - View **Billing -> Reports** and group by **Service** or **SKU** to verify which specific resource (GKE Autopilot compute, LoadBalancer, Cloud NAT, Vertex AI, or Agent Gateway) leads your daily spend.
