# Security Policy

## Reporting a Vulnerability

If you discover a security vulnerability in `k8s-troubleshooting-agent` (for example in `k8s_mcp_server` authentication, SPIFFE OIDC token verification, `AllowedCidrsMiddleware`, or Agent Gateway policies), please report it responsibly:

- **Do not open a public GitHub Issue** with exploit details or exposed tokens.
- Reach out via **GitHub Security Advisories** (**Security -> Advisories -> Report a vulnerability** on `https://github.com/amritbh/k8s-troubleshooting-agent/security`) or contact the maintainer through [amrit.cloud/blogs](https://amrit.cloud/blogs).

We will acknowledge reports promptly and coordinate a fix before public disclosure.

---

## Security Architecture & Contributor Expectations

- **Zero-Trust Identity**: Agent Runtime uses platform-issued **SPIFFE Agent Identity** (`--agent-identity`) and `k8s-mcp-server` verifies RS256 STS OIDC JWTs before forwarding Kubernetes `Impersonate-User` requests.
- **Least-Privilege Agent Gateway**: `k8s-investigator-gateway` (`AGENT_TO_ANYWHERE`) enforces explicit `DENY` policies against cluster mutations (`restart_deployment`) and secrets (`get_secret`) prior to `ALLOW` rules.
- **Read-Only Cluster RBAC**: GKE access binds exclusively to `ClusterRole/k8s-mcp-readonly`.
- **Secrets & IP Allowlisting**: Never commit API keys, bearer tokens, `.env` secrets, `*.tfstate*`, or personal IP CIDRs (`local.auto.tfvars` is gitignored).
