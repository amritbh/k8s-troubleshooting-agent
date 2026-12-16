# Contributing to `k8s-troubleshooting-agent`

Thank you for your interest in contributing to **`k8s-troubleshooting-agent`**! Contributions are welcome across Kubernetes investigation tools, MCP server capabilities, evaluation datasets, Terraform modules, observability dashboards/alerts, and documentation.

---

## 1. Getting Started Locally (Zero Cloud Cost)

You can develop and test most changes locally without a GCP account or Gemini API key:

1. **Fork & Clone**:
   ```bash
   git clone https://github.com/<your-username>/k8s-troubleshooting-agent.git
   cd k8s-troubleshooting-agent
   ```
2. **Install Dependencies (`uv` + Python 3.12+)**:
   ```bash
   uv sync --dev
   ```
3. **Run Offline Smoke Test**:
   ```bash
   uv run k8s-investigate examples/oom_crashloop.log --offline --verbose
   ```
4. **Run the Automated Offline Test Suite** (same suite enforced by GitHub Actions CI):
   ```bash
   env -u GEMINI_API_KEY -u GOOGLE_API_KEY -u GOOGLE_APPLICATION_CREDENTIALS \
     uv run pytest tests/unit tests/test_adk_agent.py tests/test_log_tools.py -v
   ```

---

## 2. Coding & Architecture Standards

- **Keep `app/agent.py` exports intact**: Always preserve `root_agent` and `app = App(root_agent=root_agent, name="app")` in [app/agent.py](app/agent.py), as `agents-cli`, `adk`, and FastAPI serving require both symbols.
- **Keep Tools Read-Only by Default**: Investigation tools in [src/k8s_investigator/k8s_tools.py](src/k8s_investigator/k8s_tools.py) and [k8s_mcp_server/](k8s_mcp_server/) must return structured dictionaries (never uncaught tracebacks) for invalid input or missing resources, and mutating/secret operations must never be enabled by default.
- **Preserve Multi-Target Compatibility**: Changes to [app/fast_api_app.py](app/fast_api_app.py) or [Dockerfile](Dockerfile) should continue supporting all three targets (`agent_runtime`, `cloud_run`, `gke`).
- **Governance Alignment**: Review [docs/governance/agent-governance.md](docs/governance/agent-governance.md) before modifying Gateway policies, SPIFFE identity wiring, Memory Bank behavior, or evaluation thresholds.

---

## 3. Running Evaluations (When Changing Prompts, Tools, or Agent Behavior)

If your PR modifies prompts, ADK instructions, or tool selection behavior, run the full evaluation suite with Vertex AI or Gemini credentials:

```bash
unset GEMINI_API_KEY GOOGLE_API_KEY
agents-cli eval run --config tests/eval/eval_config.yaml --region global --qps 2
```

Confirm all metrics (`k8s_root_cause_and_evidence`, `k8s_format_and_no_hallucination`, `k8s_tool_trajectory_and_grounding`) pass the `>= 3.5` rubric threshold (target `>= 4.2`).

---

## 4. Secret, IP & State File Hygiene (Critical Before Opening a PR)

Never commit sensitive or environment-specific files:
- API keys, `MCP_AUTH_TOKEN`, OIDC/service-account JSON keys, or `.env` files
- Personal public IPs or custom CIDR overrides (keep these in gitignored `deployment/terraform/*/local.auto.tfvars`)
- Terraform state files (`*.tfstate`, `*.tfstate.*`, `.terraform/`)

Verify cleanly before committing:

```bash
git status --short
```

---

## 5. Pull Request Process

1. Create a descriptive branch from `main`:
   - `feat/<short-description>`
   - `fix/<short-description>`
   - `docs/<short-description>`
2. Keep PRs focused, include unit tests for new Python logic, and update relevant docs in [README.md](README.md) or [troubleshooting/](troubleshooting/).
3. Fill out [.github/PULL_REQUEST_TEMPLATE.md](.github/PULL_REQUEST_TEMPLATE.md) when opening your PR.
4. Wait for the CI check (`tests/unit`, `tests/test_adk_agent.py`, `tests/test_log_tools.py`) to pass.
