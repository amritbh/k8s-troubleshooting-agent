# Boxed Incident Report Output Format

This note documents the structured terminal incident card format used by both `k8s-investigate` and `agents-cli run` (`k8s_investigation_agent`).

## Why We Added a Boxed Format

Plain Markdown works well in pull requests and documentation, but when you are scanning an incident in a terminal it is easier to read a single summary card first. The boxed output puts the incident title, status, severity, and confidence right at the top, followed by short wrapped sections for the summary, root cause, diagnostic signature, supporting evidence, timeline, and next steps.

## How It Works Across Both Runners

1. **Shared renderer (`src/k8s_investigator/models.py`)**:
   - `format_incident_box()` draws the Unicode box borders (`┌`, `─`, `┐`, `│`, `├`, `┤`, `└`, `┘`), accounts for double-width status emojis (`🔍`, `🔴`, `🟡`, `🟢`), and wraps long lines so the right border stays aligned.
   - `render_box(report)` converts any `InvestigationReport` into that boxed card, automatically filling default status codes and diagnostic signatures (such as `INCIDENT_IMAGE_PULL` / `K8S_IMAGE_PULL` or `INCIDENT_OOM_KILLED` / `K8S_OOM_KILLED`) when needed.
2. **ADK / `agents-cli` (`src/k8s_investigator/adk_agent.py`)**:
   - Rather than asking the LLM to count spaces and draw box borders by hand, `k8s_investigation_agent` calls the `format_incident_report` tool at the end of an investigation and prints the returned card verbatim.
3. **Standalone CLI (`src/k8s_investigator/cli.py`)**:
   - `k8s-investigate` defaults to `--format box`, and still supports `--format markdown` and `--format json`.

## Commands to Try

### 1. Live Cluster Investigation (`agents-cli`)

Make sure `kind-demo-cluster` (from [kind-imagepullbackoff-demo.md](kind-imagepullbackoff-demo.md)) is running and no stale API key overrides Vertex AI ADC:

```bash
unset GEMINI_API_KEY GOOGLE_API_KEY
agents-cli run "Investigate failing pods in context kind-demo-cluster namespace default, including deployment history and events"
```

![Boxed Kubernetes incident investigation output](images/04-boxed-incident-report.png)

### 2. Offline Log Investigation (`k8s-investigate`)

You can also generate the same card locally without calling an LLM by using `--offline`:

```bash
# Boxed incident card (default)
uv run k8s-investigate examples/imagepull_dns.log --offline

# Switch formats when needed
uv run k8s-investigate examples/imagepull_dns.log --offline --format markdown
uv run k8s-investigate examples/imagepull_dns.log --offline --format json
```
