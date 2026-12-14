# Deterministic Confidence Scoring

This note explains how `k8s-investigator` calculates the `CONFIDENCE` percentage shown in investigation reports across both `agents-cli` and `k8s-investigate`.

## Why Deterministic Scoring Matters

Earlier, the model picked its own confidence number (often `100%` whenever an error looked obvious). Self-reported percentages are hard to compare across runs because they do not reflect how many tools or signals actually verified the diagnosis.

To make confidence repeatable and easy to audit, `src/k8s_investigator/confidence.py` computes the score in Python from observed diagnostic signals and overrides any number suggested by the LLM.

## Scoring Rubric (`0%` to `98%`)

### When a Failure Is Diagnosed

| Signal | Points | Condition |
| :--- | :--- | :--- |
| Base score | `40` | At least one concrete finding is present |
| Known K8s failure signature | `+25` | Matches a recognized Kubernetes signature (`OOMKilled`, `CrashLoopBackOff`, `ImagePullBackOff`, `ErrImagePull`, `CreateContainerConfigError`, `FailedScheduling`, `FailedMount`, `Evicted`, `Unhealthy`, `Forbidden`, `x509`, `NXDOMAIN`, `connection refused`) |
| Unclassified error fallback | `+10` | Used instead of `+25` when only generic `ERROR` or `FATAL` lines are found |
| Verbatim evidence density | `+5` each (max `+15`) | Counts up to 3 verbatim log or cluster evidence items |
| Timeline coverage | `+4` or `+8` | `+4` for 1 timeline event, `+8` for 2 or more timeline events |
| Corroborated sources | `+5` each (max `+10`) | Distinct verified inspection sources (`logs`, `k8s_pods`, `pod_details`, `k8s_events`, `deployment_history`, `node_conditions`) |

The final score is capped at `98%` rather than `100%` because log and cluster API snapshots can still miss external factors outside the cluster.

### When No Failure Is Found

- **Verified clean (`85%` to `92%`)**: Non-empty logs or cluster resources were inspected with zero failure signatures (`base=65`, `+10` for multi-source checks, `+10` when context or pod details were inspected, capped at `92%`).
- **Insufficient data (`25%`)**: Empty log input or no verified inspection data.

### Colored Status Indicator

- `80%` and above: `🟢`
- `50%` to `79%`: `🟡`
- Below `50%`: `🔴`

## How Signals Are Collected at Runtime

1. **ADK / `agents-cli` (`src/k8s_investigator/adk_agent.py`)**:
   - An `after_tool_callback` (`_record_tool_signal`) watches every tool call in the session and records verified sources, context checks, and recognized Kubernetes signatures into `tool_context.state["k8s_signals"]`.
   - When `format_incident_report` builds the final box, it ignores any `confidence_percent` hint passed by the model and computes the score from `k8s_signals`, `evidence`, and `timeline`.
2. **Standalone CLI (`src/k8s_investigator/agent.py`)**:
   - `_score_investigation` computes `confidence_percent` and `confidence_breakdown` deterministically for both LLM and `--offline` runs.

## Example Output from `kind-demo-cluster`

Running `agents-cli run` against the broken `nginx` pod (`nginxabc:123` in `ImagePullBackOff`):

```bash
unset GEMINI_API_KEY GOOGLE_API_KEY
agents-cli run "Investigate failing pods in context kind-demo-cluster namespace default, including deployment history and events"
```

Even when the model passed `confidence_percent: 100` to `format_incident_report`, the tool computed `98%` with this exact breakdown:

```text
base=40 known_signature=+25 evidence(3)=+15 timeline(5)=+8 sources(5)=+10 => 98%
```
