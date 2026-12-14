# Avoiding Hallucinations on OOMKilled Pods and Running the 5-Step Evaluation Workflow

This note covers two connected topics: why a limited toolset hallucinates on silent `OOMKilled` crashes (the `payments-db` MySQL example), and how we run the 5-step `agents-cli eval` workflow to catch regressions before deploying.

## 1. Why a 3-Tool Agent Hallucinates on Silent `OOMKilled`

When `mysql:8.0` starts with `limits.memory: "128Mi"` (see [examples/payments-db-deployment.yaml](../examples/payments-db-deployment.yaml)), it needs roughly 400Mi+ to initialize InnoDB, so the Linux kernel OOM-kills the process in seconds:

- `kubectl logs payments-db-...` stops abruptly right after InnoDB initialization with zero mention of `OOMKilled`.
- `kubectl get events` only records `BackOff` (`Back-off restarting failed container mysql`).
- `get_deployment_history` only shows Revision 1 because it is the initial deploy.

An agent restricted to only logs, events, and deployment history sees no OOM signal anywhere, so it guesses plausible-sounding causes like missing environment variables or filesystem permission errors.

### How Our Agent Solves It

Our agent includes `get_pod_details` and `get_nodes_info` (replacing the earlier `get_node_conditions` helper) in `src/k8s_investigator/k8s_tools.py` (plus `get_service_endpoints` for Service and Endpoint checks). Calling `get_pod_details` returns:

- `last_state.terminated.reason`: `"OOMKilled"` (`exitCode: 137`)
- `resources.limits.memory`: `"128Mi"`

Combined with node status (`MemoryPressure: False`), the agent confirms a container-level `128Mi` cgroup limit kill rather than guessing.

### Reproducing `payments-db` on `kind-demo-cluster`

```bash
kubectl --context kind-demo-cluster apply -f examples/payments-db-deployment.yaml
kubectl --context kind-demo-cluster get pods -w

# Once payments-db hits OOMKilled / CrashLoopBackOff, run the agent:
unset GEMINI_API_KEY GOOGLE_API_KEY
agents-cli run "Identify the issue with pod payments-db-749547ccd-jzv6d in context kind-demo-cluster namespace default"
```

In our live run against `kind-demo-cluster`, `k8s_investigation_agent` inspected `get_pod_details`, `fetch_pod_logs(..., previous=True)`, `get_k8s_events`, `get_deployment_history`, and `get_node_conditions`, accurately reporting `Insufficient Container Memory Limit (128Mi) for MySQL 8.0` (`Exit Code 137 / Reason: OOMKilled`).

---

## 2. The 5-Step `agents-cli` Evaluation Workflow

Ensure the `eval` optional dependencies in `pyproject.toml` are synced first:

```bash
uv sync --dev --extra eval
```

### Step 1: `eval dataset synthesize` (Generate Scenarios)

```bash
unset GEMINI_API_KEY GOOGLE_API_KEY
agents-cli eval dataset synthesize \
  -n 3 \
  --max-turns 2 \
  --model gemini-3.8-flash \
  --instruction "User pastes self-contained Kubernetes pod/node log excerpts directly in the prompt..." \
  -o tests/eval/datasets/synthesized-sample.json
```

Note on Vertex AI model availability: `agents-cli eval dataset synthesize` calls Gemini Platform scenario generation (`gemini-3.8-flash`), then invokes ADK's `LlmBackedUserSimulator`, whose config currently defaults internally to `gemini-2.5-flash` without forwarding `--model`. On GCP projects where `gemini-2.5-flash` is retired/unavailable (`404 NOT_FOUND`), scenario generation succeeds while multi-turn simulation emits empty turns. To generate full multi-turn synthesized traces (`user_scenario`, `agent_data.turns`, `responses`) on this project, use the local wrapper [scripts/synthesize_eval.py](../scripts/synthesize_eval.py), which passes `LlmBackedUserSimulatorConfig(model="gemini-3.8-flash")`:

```bash
unset GEMINI_API_KEY GOOGLE_API_KEY
uv run python scripts/synthesize_eval.py \
  -n 2 \
  --max-turns 2 \
  --model gemini-3.8-flash \
  --instruction "Synthesize 2 Kubernetes incident troubleshooting scenarios where the user pastes realistic pod logs (OOMKilled and Node MemoryPressure eviction) directly in the prompt and expects the boxed terminal incident report." \
  -o artifacts/traces/synthesized-2-cases.json
```

Because synthesized traces do not include a ground-truth `reference` answer, grade them with the two reference-free metrics from `eval_config.yaml`:

```bash
unset GEMINI_API_KEY GOOGLE_API_KEY
agents-cli eval grade \
  --traces artifacts/traces/synthesized-2-cases.json \
  --config tests/eval/eval_config.yaml \
  --metrics k8s_format_and_no_hallucination,k8s_tool_trajectory_and_grounding \
  --region global \
  --qps 2
```

For deterministic CI regression testing with golden `reference` answers, we maintain the 10-case dataset in [tests/eval/datasets/k8s-incidents-10.json](../tests/eval/datasets/k8s-incidents-10.json) covering all 10 incident classes (`OOMKilled`, CPU throttling, container crash, `CrashLoopBackOff`, node memory pressure, node not ready, readiness probe failure, incorrect resource requests/limits, service with no endpoints, and service routing to unhealthy pods).

### Step 2: `eval generate` (Run Agent Inference)

```bash
agents-cli eval generate \
  --dataset tests/eval/datasets/k8s-incidents-10.json \
  --concurrency 2
```

### Step 3: `eval_config.yaml` (Define Judge Criteria)

[tests/eval/eval_config.yaml](../tests/eval/eval_config.yaml) defines three LLM-as-judge metrics scored `1..5` (pass threshold `3.5`) using `gemini-3.8-flash`:

- `k8s_root_cause_and_evidence`: Root cause accuracy, verbatim line-numbered or pod-state evidence, and actionable remediation.
- `k8s_format_and_no_hallucination`: Boxed report formatting compliance and strict grounding in observed logs/events.
- `k8s_tool_trajectory_and_grounding`: Audits `{agent_data}` tool calls and responses (`load_logs_from_text`, `get_pod_details`, `get_service_endpoints`, `format_incident_report`, etc.) against the final report.

### Step 4: `eval grade` (or combined `eval run`)

```bash
# Run 10-case incident dataset (static logs/events)
agents-cli eval run \
  --dataset tests/eval/datasets/k8s-incidents-10.json \
  --config tests/eval/eval_config.yaml \
  --region global \
  --concurrency 2 \
  --qps 2

# Run live-cluster dataset against kind-demo-cluster (payments-db OOMKilled, nginx, Service/Endpoints)
agents-cli eval run \
  --dataset tests/eval/datasets/live-kind-cluster.json \
  --config tests/eval/eval_config.yaml \
  --region global \
  --concurrency 1 \
  --qps 2
```

Observed results:

- **10-case dataset ([k8s-incidents-10.json](../tests/eval/datasets/k8s-incidents-10.json))**:
  - `k8s_root_cause_and_evidence`: `10/10` valid, `0` errors, `mean_score: 5.0000`, `pass_rate: 1.0000`
  - `k8s_format_and_no_hallucination`: `10/10` valid, `0` errors, `mean_score: 5.0000`, `pass_rate: 1.0000`
  - `k8s_tool_trajectory_and_grounding`: `10/10` valid, `0` errors, `mean_score: 5.0000`, `pass_rate: 1.0000`
- **Live cluster dataset ([live-kind-cluster.json](../tests/eval/datasets/live-kind-cluster.json))**:
  - `3/3` valid, `0` errors, `mean_score: 5.0000`, `pass_rate: 1.0000` across all three metrics.

### Step 5: `eval compare` (Before vs. After Regression Diff)

During an earlier run of `k8s-incidents-10.json`, `case[0]` (`01_oom_killed_mysql`) scored `2.0` on `k8s_format_and_no_hallucination` because mentioning `payments-db` caused the agent to also query the live `payments-db` pod on `kind-demo-cluster` and mix live timestamps with the pasted log snippet. Isolating `case[0]` as a pasted-log test (`billing-db-749547ccd-jzv6d`) and running `eval compare` verified the fix (`4.90 -> 5.00` on root cause, `4.70 -> 5.00` on formatting/grounding):

```bash
agents-cli eval compare \
  artifacts/grade_results/results_20261213_220353.json \
  artifacts/grade_results/results_20261213_220658.json
```
