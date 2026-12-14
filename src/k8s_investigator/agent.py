"""Kubernetes log investigation agent powered by Gemini tool calling + offline fallback."""

from __future__ import annotations

import json
import os
from typing import Any, Callable

from google import genai
from google.genai import types

from k8s_investigator.confidence import (
    ConfidenceSignals,
    compute_confidence_score,
    has_known_k8s_signature,
)
from k8s_investigator.log_tools import LogStore, build_investigation_tools
from k8s_investigator.models import (
    EvidenceItem,
    Finding,
    InvestigationReport,
    InvestigationStep,
    Severity,
    StructuredSynthesis,
    TimelineEvent,
)

DEFAULT_MODEL = "gemini-3.5-flash"

SYSTEM_PROMPT = """You are a senior Kubernetes SRE investigating an incident solely from supplied logs.

Investigation protocol:
1. Always inspect the logs using your tools before drawing conclusions:
   - Start with `summarize_logs` and `detect_k8s_patterns`.
   - Call `extract_timeline` to see chronological errors and state transitions.
   - Use `search_logs` and `get_log_window` to inspect surrounding context, stack traces, and root triggers.
2. Ground every single claim in verbatim evidence returned by the tools:
   - Cite exact `source`, `line_number`, `timestamp` (if available), and exact `excerpt`.
   - Distinguish symptoms (e.g. CrashLoopBackOff, Readiness probe failed) from underlying causes (e.g. OOMKilled, missing Secret, DB connection refused).
   - If the logs do not contain enough information to be certain of a root cause, state that clearly and recommend the exact `kubectl` commands needed to confirm.
3. Never fabricate log lines, timestamps, pod names, or line numbers."""

_PATTERN_PLAYBOOK: dict[str, dict[str, Any]] = {
    "oom_killed": {
        "title": "Container OOMKilled (Memory Exhaustion)",
        "root_cause": "Container memory usage exceeded its cgroup memory limit or node memory capacity, triggering the kernel OOM killer (exit code 137).",
        "recommendations": [
            "Inspect pod memory limits/requests and recent usage (`kubectl describe pod <pod>` and `kubectl top pod <pod>`).",
            "Profile application memory consumption or check for memory leaks / unbounded caches.",
            "Increase `resources.limits.memory` if the workload legitimately needs more memory.",
        ],
    },
    "crash_loop_backoff": {
        "title": "Pod Entering CrashLoopBackOff",
        "root_cause": "Container repeatedly exited shortly after startup, causing kubelet to apply exponential restart back-off.",
        "recommendations": [
            "Check previous container termination reason (`kubectl describe pod <pod>` and `kubectl logs <pod> --previous`).",
            "Correlate earlier fatal errors, panics, or OOM events immediately preceding the restart.",
        ],
    },
    "image_pull_failure": {
        "title": "Container Image Pull Failure",
        "root_cause": "Kubelet could not pull the configured container image due to an invalid tag/registry, missing imagePullSecrets, or registry network error.",
        "recommendations": [
            "Verify the image name, tag, and digest in the Pod spec.",
            "Confirm `imagePullSecrets` exist in the same namespace and have registry pull permissions.",
        ],
    },
    "container_config_error": {
        "title": "Missing ConfigMap / Secret or Invalid Container Config",
        "root_cause": "Pod references a ConfigMap, Secret, or environment configuration key that does not exist or cannot be mounted.",
        "recommendations": [
            "List referenced ConfigMaps and Secrets in the pod namespace (`kubectl get configmap,secret -n <ns>`).",
            "Verify exact key names match `envFrom`, `valueFrom`, or volume mounts.",
        ],
    },
    "probe_failure": {
        "title": "Kubernetes Health Probe Failure",
        "root_cause": "Readiness, liveness, or startup probe timed out or returned a non-healthy status, leading to endpoint removal or container restart.",
        "recommendations": [
            "Compare probe `initialDelaySeconds`, `timeoutSeconds`, and `periodSeconds` against actual startup/response latency.",
            "Check downstream dependency errors occurring at the same timestamp as the probe failures.",
        ],
    },
    "pod_eviction_or_pressure": {
        "title": "Pod Eviction / Node Resource Pressure",
        "root_cause": "Node experienced MemoryPressure, DiskPressure, or ephemeral-storage exhaustion and evicted pods to reclaim resources.",
        "recommendations": [
            "Inspect node conditions and allocatable resources (`kubectl describe node <node>`).",
            "Add ephemeral-storage / memory limits or clean up excessive container logs/temp files.",
        ],
    },
    "scheduling_failure": {
        "title": "Pod Scheduling Failure",
        "root_cause": "Kube-scheduler could not find a node satisfying CPU/memory requests, taints/tolerations, or affinity rules.",
        "recommendations": [
            "Check node capacity, taints, and labels (`kubectl describe nodes`).",
            "Review pod resource requests, `nodeSelector`, `affinity`, and `tolerations`.",
        ],
    },
    "network_dns_failure": {
        "title": "Network Connectivity or DNS Resolution Failure",
        "root_cause": "Pod could not resolve service hostnames or establish TCP connections to an upstream/downstream dependency.",
        "recommendations": [
            "Verify target Service/Endpoints exist (`kubectl get svc,endpoints -n <ns>`).",
            "Check CoreDNS pod health and any restrictive NetworkPolicies in the namespace.",
        ],
    },
    "rbac_auth_failure": {
        "title": "Kubernetes RBAC Authorization Failure",
        "root_cause": "The ServiceAccount or user lacks required RBAC Role/ClusterRole permissions for the requested Kubernetes API operation.",
        "recommendations": [
            "Review the pod's `serviceAccountName` and bound Roles/ClusterRoles (`kubectl auth can-i --as=system:serviceaccount:<ns>:<sa> ...`).",
        ],
    },
    "tls_cert_error": {
        "title": "TLS / X.509 Certificate Error",
        "root_cause": "TLS handshake failed due to an expired certificate, untrusted CA, or hostname mismatch.",
        "recommendations": [
            "Inspect certificate validity dates and SANs (`openssl x509 -text -noout`).",
            "Ensure the expected CA bundle is mounted and cert-manager / secrets are up to date.",
        ],
    },
    "volume_mount_failure": {
        "title": "PersistentVolume Attach or Mount Failure",
        "root_cause": "Kubelet or CSI driver failed to attach or mount a PersistentVolume to the node.",
        "recommendations": [
            "Check PVC/PV status and CSI controller logs (`kubectl describe pvc <pvc> -n <ns>`).",
            "If Multi-Attach occurred, check whether an old pod is terminating on another node.",
        ],
    },
    "runtime_panic_or_exception": {
        "title": "Application Panic / Fatal Runtime Exception",
        "root_cause": "The containerized application crashed with an unhandled exception, panic, or fatal signal.",
        "recommendations": [
            "Inspect the full stack trace around the panic/exception line to locate the failing code path or bad input.",
        ],
    },
}


class MissingCredentialsError(RuntimeError):
    """Raised when Gemini API credentials are required but unavailable."""


def _summarize_tool_result(tool_name: str, result: dict[str, Any]) -> str:
    if tool_name == "summarize_logs":
        return f"total_lines={result.get('total_lines', 0)}, levels={result.get('level_counts', {})}"
    if tool_name == "detect_k8s_patterns":
        names = [f["pattern"] for f in result.get("findings", [])]
        return f"patterns_detected={result.get('patterns_detected', 0)} ({', '.join(names) or 'none'})"
    if tool_name == "search_logs":
        return f"query={result.get('query')!r}, total_matches={result.get('total_matches', 0)}"
    if tool_name == "get_log_window":
        return f"lines={result.get('start_line')}..{result.get('end_line')}"
    if tool_name == "extract_timeline":
        return f"event_count={result.get('event_count', 0)}"
    return "completed"


def _highest_severity(severities: list[Severity]) -> Severity:
    order: list[Severity] = ["critical", "high", "medium", "low"]
    for level in order:
        if level in severities:
            return level
    return "low"


class K8sInvestigationAgent:
    """Investigates Kubernetes logs using Gemini tool calls or deterministic offline analysis."""

    def __init__(
        self,
        model: str | None = None,
        max_steps: int = 8,
        client: Any | None = None,
        step_callback: Callable[[InvestigationStep], None] | None = None,
    ) -> None:
        self.model = model or os.environ.get("GEMINI_MODEL") or DEFAULT_MODEL
        self.max_steps = max(1, max_steps)
        self._client = client
        self._step_callback = step_callback

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        has_api_key = bool(
            os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
        )
        use_vertex = os.environ.get("GOOGLE_GENAI_USE_VERTEXAI", "").lower() in {
            "1",
            "true",
            "yes",
        }
        if not has_api_key and not use_vertex:
            raise MissingCredentialsError(
                "No Gemini credentials configured. Set GEMINI_API_KEY/GOOGLE_API_KEY, "
                "configure Vertex AI (GOOGLE_GENAI_USE_VERTEXAI=TRUE with GOOGLE_CLOUD_PROJECT), "
                "or pass --offline for deterministic local analysis."
            )
        self._client = genai.Client()
        return self._client

    def _record_step(
        self,
        steps: list[InvestigationStep],
        tool_name: str,
        arguments: dict[str, Any],
        result: dict[str, Any],
    ) -> None:
        step = InvestigationStep(
            step=len(steps) + 1,
            tool_name=tool_name,
            arguments=arguments,
            result_summary=_summarize_tool_result(tool_name, result),
        )
        steps.append(step)
        if self._step_callback is not None:
            self._step_callback(step)

    def investigate(
        self,
        store: LogStore,
        query: str = "Investigate these Kubernetes logs, identify the root cause(s), and provide detailed analysis with supporting evidence.",
        offline: bool = False,
    ) -> InvestigationReport:
        """Run a log investigation and return a structured InvestigationReport."""
        summary = store.summarize()
        if store.total_lines == 0:
            score, breakdown = compute_confidence_score(ConfidenceSignals())
            return InvestigationReport(
                mode="offline" if offline else "llm",
                model=None if offline else self.model,
                query=query,
                log_summary=summary,
                confidence_percent=score,
                confidence_breakdown=breakdown,
                executive_summary="No log lines were provided in the input.",
                primary_root_cause="Insufficient data: the supplied log input is empty.",
                overall_severity="low",
                findings=[],
                timeline=[],
                next_steps=["Provide non-empty pod, node, or cluster event logs and re-run the investigation."],
                investigation_steps=[],
            )

        if offline:
            return self._investigate_offline(store, query, summary)
        return self._investigate_with_llm(store, query, summary)

    def _investigate_offline(
        self,
        store: LogStore,
        query: str,
        summary: dict[str, Any],
    ) -> InvestigationReport:
        """Run deterministic evidence-based investigation without calling an external LLM."""
        steps: list[InvestigationStep] = []
        self._record_step(steps, "summarize_logs", {}, summary)

        patterns = store.detect_patterns(max_matches_per_pattern=5)
        self._record_step(
            steps, "detect_k8s_patterns", {"max_matches_per_pattern": 5}, patterns
        )

        timeline_data = store.extract_timeline(include_warnings=True, max_events=25)
        self._record_step(
            steps,
            "extract_timeline",
            {"include_warnings": True, "max_events": 25},
            timeline_data,
        )

        findings: list[Finding] = []
        inspected_windows: set[tuple[int, int]] = set()
        for item in patterns["findings"]:
            pattern_name = item["pattern"]
            playbook = _PATTERN_PLAYBOOK.get(pattern_name, {})
            first_match = item["matches"][0]
            window_key = (
                max(1, first_match["line_number"] - 2),
                min(store.total_lines, first_match["line_number"] + 2),
            )
            if window_key not in inspected_windows:
                inspected_windows.add(window_key)
                window = store.get_window(window_key[0], window_key[1])
                self._record_step(
                    steps,
                    "get_log_window",
                    {
                        "start_line": window["start_line"],
                        "end_line": window["end_line"],
                    },
                    window,
                )

            evidence = [
                EvidenceItem(
                    source=m["source"],
                    line_number=m["line_number"],
                    timestamp=m["timestamp"],
                    excerpt=m["excerpt"],
                    relevance=f"Matched `{pattern_name}` signature ({item['description']})",
                )
                for m in item["matches"]
            ]
            findings.append(
                Finding(
                    title=playbook.get("title", pattern_name.replace("_", " ").title()),
                    category=item["category"],
                    severity=item["severity"],
                    confidence="high" if item["match_count"] >= 1 else "medium",
                    summary=f"{item['description']} Observed {item['match_count']} matching line(s).",
                    root_cause=playbook.get("root_cause", item["description"]),
                    evidence=evidence,
                    recommendations=playbook.get("recommendations", []),
                )
            )

        # If no known K8s pattern matched, fall back to ERROR/FATAL lines as evidence.
        if not findings:
            error_events = [
                ev
                for ev in timeline_data["events"]
                if ev["level"] in {"FATAL", "PANIC", "ERROR"}
            ]
            if error_events:
                findings.append(
                    Finding(
                        title="Application or Component Errors Detected",
                        category="general_errors",
                        severity="medium",
                        confidence="medium",
                        summary=f"Detected {len(error_events)} error-level log line(s), though no standard Kubernetes failure signature matched.",
                        root_cause="Unclassified application or runtime error; inspect the referenced log excerpts and surrounding stack trace.",
                        evidence=[
                            EvidenceItem(
                                source=ev["source"],
                                line_number=ev["line_number"],
                                timestamp=ev["timestamp"],
                                excerpt=ev["excerpt"],
                                relevance=f"Log line logged at {ev['level']} severity.",
                            )
                            for ev in error_events[:5]
                        ],
                        recommendations=[
                            "Inspect full context around the error lines above and check `kubectl describe pod <pod>` for pod events."
                        ],
                    )
                )

        timeline = [
            TimelineEvent(
                timestamp=ev["timestamp"],
                line_number=ev["line_number"],
                source=ev["source"],
                severity=ev["level"],
                event=ev["excerpt"],
            )
            for ev in timeline_data["events"]
        ]

        if findings:
            severities: list[Severity] = [f.severity for f in findings]
            overall = _highest_severity(severities)
            top = findings[0]
            executive_summary = (
                f"Analyzed {summary['total_lines']} log line(s) across {len(summary['sources'])} source(s). "
                f"Identified {len(findings)} finding(s); primary issue: {top.title}."
            )
            primary_root_cause = top.root_cause
            next_steps = list(
                dict.fromkeys(rec for f in findings for rec in f.recommendations)
            )[:6]
        else:
            overall = "low"
            executive_summary = (
                f"Analyzed {summary['total_lines']} log line(s). "
                "No known Kubernetes failure patterns or error-level entries were detected."
            )
            primary_root_cause = "No failures found in the provided log sample."
            next_steps = [
                "If an incident is still suspected, include earlier logs (`--previous`), kube-apiserver/scheduler events (`kubectl get events --sort-by=.lastTimestamp`), or describe output."
            ]

        score, breakdown = _score_investigation(
            findings=findings,
            timeline=timeline,
            steps=steps,
            summary=summary,
        )
        return InvestigationReport(
            mode="offline",
            model=None,
            query=query,
            log_summary=summary,
            confidence_percent=score,
            confidence_breakdown=breakdown,
            executive_summary=executive_summary,
            primary_root_cause=primary_root_cause,
            overall_severity=overall,
            findings=findings,
            timeline=timeline,
            next_steps=next_steps,
            investigation_steps=steps,
        )

    def _investigate_with_llm(
        self,
        store: LogStore,
        query: str,
        summary: dict[str, Any],
    ) -> InvestigationReport:
        """Run an iterative Gemini tool-calling investigation followed by structured synthesis."""
        client = self._get_client()
        tools = build_investigation_tools(store)
        tool_map = {fn.__name__: fn for fn in tools}
        steps: list[InvestigationStep] = []

        contents: list[Any] = [
            types.Content(
                role="user",
                parts=[
                    types.Part.from_text(
                        text=(
                            f"Investigation request: {query}\n\n"
                            f"Log overview: {summary['total_lines']} line(s) from {summary['sources']}.\n"
                            "Use your tools to investigate the logs thoroughly and gather verbatim evidence with exact line numbers."
                        )
                    )
                ],
            )
        ]

        investigate_config = types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT,
            tools=tools,
            temperature=0.1,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        )

        last_text = ""
        for _ in range(self.max_steps):
            response = client.models.generate_content(
                model=self.model,
                contents=contents,
                config=investigate_config,
            )

            candidate_content = (
                response.candidates[0].content
                if getattr(response, "candidates", None)
                else None
            )
            if candidate_content is not None:
                contents.append(candidate_content)

            function_calls = list(getattr(response, "function_calls", None) or [])
            if not function_calls:
                last_text = getattr(response, "text", None) or ""
                break

            response_parts: list[types.Part] = []
            for fc in function_calls:
                fn_name = fc.name
                fn_args = dict(fc.args or {})
                fn = tool_map.get(fn_name)
                if fn is None:
                    result: dict[str, Any] = {"error": f"Unknown tool: {fn_name}"}
                else:
                    try:
                        result = fn(**fn_args)
                    except Exception as exc:  # noqa: BLE001
                        result = {"error": f"Tool execution failed: {exc}"}

                self._record_step(steps, fn_name, fn_args, result)
                response_parts.append(
                    types.Part(
                        function_response=types.FunctionResponse(
                            name=fn_name,
                            response=result,
                            id=getattr(fc, "id", None),
                        )
                    )
                )

            contents.append(types.Content(role="user", parts=response_parts))

        synthesis_prompt = (
            "Synthesize everything you observed from the tool outputs into the required JSON report schema. "
            "Every finding MUST include exact `source`, `line_number`, `excerpt`, and `relevance` from the logs you inspected."
        )
        if last_text:
            synthesis_prompt += f"\n\nYour preliminary investigation notes:\n{last_text}"

        contents.append(
            types.Content(
                role="user",
                parts=[types.Part.from_text(text=synthesis_prompt)],
            )
        )

        synthesis_config = types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT,
            temperature=0.1,
            response_mime_type="application/json",
            response_schema=StructuredSynthesis,
        )
        synth_response = client.models.generate_content(
            model=self.model,
            contents=contents,
            config=synthesis_config,
        )

        parsed = getattr(synth_response, "parsed", None)
        if isinstance(parsed, StructuredSynthesis):
            synthesis = parsed
        elif isinstance(parsed, dict):
            synthesis = StructuredSynthesis.model_validate(parsed)
        else:
            raw_json = getattr(synth_response, "text", None) or ""
            synthesis = StructuredSynthesis.model_validate_json(
                json.dumps(json.loads(raw_json))
            )

        score, breakdown = _score_investigation(
            findings=synthesis.findings,
            timeline=synthesis.timeline,
            steps=steps,
            summary=summary,
            diagnostic_signature=synthesis.diagnostic_signature or "",
        )
        return InvestigationReport(
            mode="llm",
            model=self.model,
            query=query,
            log_summary=summary,
            incident_title=synthesis.incident_title,
            incident_status=synthesis.incident_status,
            confidence_percent=score,
            confidence_breakdown=breakdown,
            diagnostic_signature=synthesis.diagnostic_signature,
            executive_summary=synthesis.executive_summary,
            primary_root_cause=synthesis.primary_root_cause,
            overall_severity=synthesis.overall_severity,
            findings=synthesis.findings,
            timeline=synthesis.timeline,
            next_steps=synthesis.next_steps,
            investigation_steps=steps,
        )


def _score_investigation(
    *,
    findings: list[Finding],
    timeline: list[TimelineEvent],
    steps: list[InvestigationStep],
    summary: dict[str, Any],
    diagnostic_signature: str = "",
) -> tuple[int, str]:
    """Compute a deterministic confidence score from observed evidence and tool coverage."""
    evidence_count = sum(len(f.evidence) for f in findings)
    known_sig = any(
        f.category != "general_errors"
        or has_known_k8s_signature(f"{f.title} {f.root_cause} {diagnostic_signature}")
        for f in findings
    )
    tool_names = {s.tool_name for s in steps}
    corroborated = len(
        tool_names & {"detect_k8s_patterns", "extract_timeline", "get_log_window", "search_logs"}
    )
    return compute_confidence_score(
        ConfidenceSignals(
            has_finding=bool(findings),
            known_signature_match=known_sig,
            evidence_count=evidence_count,
            timeline_count=len(timeline),
            corroborated_sources=max(corroborated, min(2, len(findings))),
            context_inspected=bool(tool_names & {"get_log_window", "search_logs"}),
            no_incident_verified=bool(summary.get("total_lines", 0) > 0),
        )
    )
