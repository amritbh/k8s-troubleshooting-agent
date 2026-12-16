## Summary

<!-- Briefly describe what this PR changes and why. -->

## Area / Component

- [ ] Agent logic / ADK tools (`src/k8s_investigator/`, `app/`)
- [ ] GKE MCP server (`k8s_mcp_server/`)
- [ ] Infrastructure / Security policies (`deployment/terraform/`)
- [ ] Evaluations / Tests (`tests/`)
- [ ] Documentation / Runbooks (`README.md`, `docs/`, `troubleshooting/`)

## Verification

<!-- Paste the test / eval command outputs you ran. -->

- [ ] Ran `env -u GEMINI_API_KEY -u GOOGLE_API_KEY uv run pytest tests/unit tests/test_adk_agent.py tests/test_log_tools.py -v`
- [ ] Ran `agents-cli eval run --config tests/eval/eval_config.yaml --region global --qps 2` (required if agent prompts or tools changed)

## Security & Hygiene Checklist

- [ ] No secrets, API keys, `.env` values, or personal IP addresses committed
- [ ] No `local.auto.tfvars` or `*.tfstate*` files staged
- [ ] `app/agent.py` still exports `root_agent` and `app` (if touched)
- [ ] Documentation / runbooks updated if user-facing behavior changed
