# Next Phase Plan: MCP Connectivity & Memory Bank (Pillar 2)

Our agent (`k8s-investigator`) is deployed and verified across **Agent Runtime**, **Cloud Run**, and **GKE Autopilot**. The next five implementation steps add the two missing production capabilities: **MCP** for secure remote cluster inspection and **Memory Bank** for cross-session incident recall.

## 1. Why Do We Need MCP?

During local development, `k8s-investigator` ran on a laptop alongside a local `kind` cluster using local `kubeconfig` credentials. Once deployed to a managed platform like **Vertex AI Agent Runtime**, the hosted container has no local `kubeconfig` to inspect a remote **GKE cluster** (`k8s-agent-cluster`). Deploying an in-cluster **MCP server** inside GKE lets the agent connect securely over MCP as a remote client while keeping Kubernetes credentials strictly inside the cluster.

![Why do we need MCP architecture diagram](images/01-why-mcp.jpg)

---

## 2. Why Do We Need Memory Bank?

Managed sessions on Agent Runtime preserve conversation history within a single session (`Session 1`), but any fresh session (`Session 2`) starts from zero. If `payment-service` hits `CrashLoopBackOff` on Day 0 and fails again on Day 7, **Memory Bank** on the Gemini Enterprise Agent Platform lets `k8s-investigator` recall root causes and fixes learned in past incidents before starting an investigation from scratch.

![Why do we need Memory Bank diagram](images/02-why-memory-bank.jpg)

---

## 3. 5-Step Implementation Plan

![5-step MCP and Memory Bank implementation plan](images/03-mcp-memory-bank-plan.jpg)

1. **Step 1 - Target Agent Runtime**: Switch the active project configuration back to `agent_runtime` for managed session hosting, built-in observability, and native Memory Bank support.
2. **Step 2 - Deploy In-Cluster MCP Server on GKE**: Deploy a read-only Kubernetes MCP server inside `k8s-agent-cluster` with in-cluster RBAC exposing 5 troubleshooting tools (`pods`, `logs`, `events`, `nodes`, etc.) over an IP-allowlisted LoadBalancer, and configure `k8s-investigator` as a remote MCP client.
3. **Step 3 - Verify Live MCP Connection**: Confirm the hosted Agent Runtime instance completes the MCP handshake, discovers the 5 tools, and retrieves live pod and node state from GKE without any local `kubeconfig`.
4. **Step 4 - Enable Memory Bank**: Wire Memory Bank so resolved incident root causes are persisted after investigations and queried automatically on new alerts, inspectable in Google Cloud Console.
5. **Step 5 - Add Memory-Recall Evaluation**: Add an evaluation test case in `tests/eval/` verifying cross-session memory recall and regression safety for future updates.
