"""Structured data models and Markdown renderer for investigation reports."""

from __future__ import annotations

import textwrap
import unicodedata
from typing import Any, Literal
from pydantic import BaseModel, Field

from k8s_investigator.confidence import (
    ConfidenceSignals,
    compute_confidence_score,
    has_known_k8s_signature,
)

Severity = Literal["critical", "high", "medium", "low"]
Confidence = Literal["high", "medium", "low"]


class EvidenceItem(BaseModel):
    """Exact log-line evidence supporting a finding."""

    source: str = Field(description="Log file path or input source name.")
    line_number: int = Field(ge=1, description="1-based line number in the log store.")
    timestamp: str | None = Field(default=None, description="Timestamp extracted from the log line, if available.")
    excerpt: str = Field(description="Verbatim log line or snippet.")
    relevance: str = Field(description="Why this line supports the finding.")


class TimelineEvent(BaseModel):
    """Key event in the incident timeline."""

    timestamp: str | None = Field(default=None, description="Event timestamp if present.")
    line_number: int = Field(ge=1, description="1-based line number of the event.")
    source: str = Field(default="stdin", description="Log source name.")
    severity: str = Field(description="Event level or severity (e.g. ERROR, FATAL, WARN).")
    event: str = Field(description="Short description of what happened.")


class Finding(BaseModel):
    """Single diagnosed issue backed by verbatim log evidence."""

    title: str = Field(description="Concise title of the issue.")
    category: str = Field(description="Failure category (e.g. memory, lifecycle, image, networking, config).")
    severity: Severity = Field(description="Impact severity.")
    confidence: Confidence = Field(description="Diagnostic confidence based on available log evidence.")
    summary: str = Field(description="Detailed explanation of what was observed.")
    root_cause: str = Field(description="Most likely underlying root cause.")
    evidence: list[EvidenceItem] = Field(
        default_factory=list,
        description="Supporting log excerpts with exact line numbers.",
    )
    recommendations: list[str] = Field(
        default_factory=list,
        description="Actionable remediation or verification steps.",
    )


class StructuredSynthesis(BaseModel):
    """Schema requested from the LLM during the final synthesis phase."""

    incident_title: str | None = Field(
        default=None,
        description="Short incident headline (e.g. 'Container Image Pull Failure').",
    )
    incident_status: str | None = Field(
        default=None,
        description="Machine-readable status code (e.g. 'INCIDENT_IMAGE_PULL', 'INCIDENT_OOM_KILLED').",
    )
    confidence_percent: int | None = Field(
        default=None,
        ge=0,
        le=100,
        description="Diagnostic confidence percentage from 0 to 100.",
    )
    diagnostic_signature: str | None = Field(
        default=None,
        description="Short signature identifier (e.g. 'K8S_IMAGE_PULL', 'K8S_OOM_KILLED').",
    )
    executive_summary: str = Field(description="High-level summary of the incident and investigation outcome.")
    primary_root_cause: str = Field(description="Concise statement of the primary root cause.")
    overall_severity: Severity = Field(description="Overall incident severity.")
    findings: list[Finding] = Field(
        default_factory=list,
        description="Detailed findings, each backed by exact line-numbered log evidence.",
    )
    timeline: list[TimelineEvent] = Field(
        default_factory=list,
        description="Chronological sequence of key incident events.",
    )
    next_steps: list[str] = Field(
        default_factory=list,
        description="Prioritized follow-up checks (kubectl commands, config fixes, etc.).",
    )


class InvestigationStep(BaseModel):
    """Trace record of a single tool invocation during investigation."""

    step: int = Field(ge=1)
    tool_name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    result_summary: str


class InvestigationReport(StructuredSynthesis):
    """Complete investigation output including metadata and tool trace."""

    mode: Literal["llm", "offline"] = "llm"
    model: str | None = None
    query: str = "Investigate the Kubernetes logs and identify root causes with supporting evidence."
    log_summary: dict[str, Any] = Field(default_factory=dict)
    confidence_breakdown: str | None = None
    investigation_steps: list[InvestigationStep] = Field(default_factory=list)


def render_markdown(report: InvestigationReport) -> str:
    """Render an InvestigationReport as readable Markdown."""
    lines: list[str] = [
        "# Kubernetes Log Investigation Report",
        "",
        f"- **Mode**: `{report.mode}`" + (f" (`{report.model}`)" if report.model else ""),
        f"- **Overall Severity**: `{report.overall_severity.upper()}`",
        f"- **Lines Analyzed**: {report.log_summary.get('total_lines', 0)}",
    ]

    sources = report.log_summary.get("sources") or []
    if sources:
        lines.append(f"- **Sources**: {', '.join(f'`{s}`' for s in sources)}")

    time_range = report.log_summary.get("time_range")
    if isinstance(time_range, dict) and time_range.get("start"):
        lines.append(f"- **Time Range**: `{time_range['start']}` -> `{time_range['end']}`")

    pods = report.log_summary.get("pods") or []
    if pods:
        lines.append(f"- **Pods**: {', '.join(f'`{p}`' for p in pods)}")

    lines.extend(
        [
            "",
            "## Executive Summary",
            "",
            report.executive_summary,
            "",
            "## Primary Root Cause",
            "",
            report.primary_root_cause,
            "",
            "## Detailed Findings & Supporting Evidence",
            "",
        ]
    )

    if not report.findings:
        lines.append("No concrete failure signatures were detected in the supplied logs.")
        lines.append("")
    else:
        for idx, finding in enumerate(report.findings, start=1):
            lines.extend(
                [
                    f"### {idx}. {finding.title}",
                    f"- **Category**: `{finding.category}` | **Severity**: `{finding.severity}` | **Confidence**: `{finding.confidence}`",
                    f"- **Summary**: {finding.summary}",
                    f"- **Root Cause**: {finding.root_cause}",
                    "",
                    "**Supporting Evidence:**",
                ]
            )
            if not finding.evidence:
                lines.append("- _No specific log lines attached._")
            else:
                for ev in finding.evidence:
                    ts_part = f" `{ev.timestamp}`" if ev.timestamp else ""
                    lines.append(
                        f"- `{ev.source}:L{ev.line_number}`{ts_part}: {ev.relevance}"
                    )
                    lines.append(f"  > `{ev.excerpt}`")

            if finding.recommendations:
                lines.append("")
                lines.append("**Recommendations:**")
                for rec in finding.recommendations:
                    lines.append(f"- {rec}")
            lines.append("")

    if report.timeline:
        lines.extend(["## Incident Timeline", ""])
        for event in report.timeline:
            ts = f"`{event.timestamp}` " if event.timestamp else ""
            lines.append(
                f"- {ts}[`{event.source}:L{event.line_number}`] **{event.severity}**: {event.event}"
            )
        lines.append("")

    if report.next_steps:
        lines.extend(["## Recommended Next Steps", ""])
        for idx, step in enumerate(report.next_steps, start=1):
            lines.append(f"{idx}. {step}")
        lines.append("")

    if report.investigation_steps:
        lines.extend(["## Investigation Trace", ""])
        for step in report.investigation_steps:
            args_str = ", ".join(f"{k}={v!r}" for k, v in step.arguments.items())
            lines.append(
                f"{step.step}. `{step.tool_name}({args_str})` -> {step.result_summary}"
            )
        lines.append("")

    return "\n".join(lines)


_CATEGORY_CODE_MAP: dict[str, tuple[str, str]] = {
    "memory": ("INCIDENT_OOM_KILLED", "K8S_OOM_KILLED"),
    "lifecycle": ("INCIDENT_CRASH_LOOP", "K8S_CRASH_LOOP"),
    "image": ("INCIDENT_IMAGE_PULL", "K8S_IMAGE_PULL"),
    "config": ("INCIDENT_CONFIG_ERROR", "K8S_CONFIG_ERROR"),
    "healthcheck": ("INCIDENT_PROBE_FAILURE", "K8S_PROBE_FAILURE"),
    "node_resources": ("INCIDENT_NODE_PRESSURE", "K8S_NODE_PRESSURE"),
    "scheduling": ("INCIDENT_SCHEDULING", "K8S_FAILED_SCHEDULING"),
    "networking": ("INCIDENT_NETWORK_DNS", "K8S_NETWORK_DNS"),
    "auth_rbac": ("INCIDENT_RBAC_FORBIDDEN", "K8S_RBAC_FORBIDDEN"),
    "tls": ("INCIDENT_TLS_ERROR", "K8S_TLS_ERROR"),
    "storage": ("INCIDENT_VOLUME_MOUNT", "K8S_VOLUME_MOUNT"),
    "application_crash": ("INCIDENT_APP_CRASH", "K8S_APP_CRASH"),
    "general_errors": ("INCIDENT_ERROR_DETECTED", "K8S_GENERAL_ERROR"),
}

_CONFIDENCE_PCT_MAP: dict[Confidence, int] = {
    "high": 95,
    "medium": 72,
    "low": 45,
}


def _display_width(text: str) -> int:
    """Estimate terminal cell width including wide emoji symbols."""
    width = 0
    for ch in text:
        if ch in {"\ufe0f", "\u200d"} or unicodedata.combining(ch):
            continue
        if ord(ch) >= 0x1F300 or unicodedata.east_asian_width(ch) in {"W", "F"}:
            width += 2
        else:
            width += 1
    return width


def _pad_cell(text: str, inner_width: int) -> str:
    pad = max(0, inner_width - _display_width(text))
    return f"│ {text}{' ' * pad} │"


def _wrap_block(text: str, inner_width: int, indent: str = "") -> list[str]:
    """Wrap multi-line text safely to fit inside the terminal box."""
    out: list[str] = []
    avail = max(20, inner_width - _display_width(indent))
    for raw_line in text.splitlines():
        if not raw_line.strip():
            out.append("")
            continue
        wrapped = textwrap.wrap(
            raw_line,
            width=avail,
            break_long_words=True,
            break_on_hyphens=False,
        )
        for chunk in wrapped:
            out.append(f"{indent}{chunk}")
    return out


def _wrap_labeled_field(label: str, value: str, inner_width: int) -> list[str]:
    """Wrap a fixed-width metadata row (`LABEL       value`) inside the box."""
    prefix = f"{label:<12}"
    avail = max(20, inner_width - _display_width(prefix))
    chunks = textwrap.wrap(
        value,
        width=avail,
        break_long_words=True,
        break_on_hyphens=False,
    ) or [value]
    indent = " " * len(prefix)
    return [f"{prefix if idx == 0 else indent}{chunk}" for idx, chunk in enumerate(chunks)]


def _severity_dot(severity: str) -> str:
    lvl = severity.lower()
    if lvl in {"critical", "high"}:
        return "🔴"
    if lvl == "medium":
        return "🟡"
    return "🟢"


def _confidence_dot(confidence_percent: int) -> str:
    if confidence_percent >= 80:
        return "🟢"
    if confidence_percent >= 50:
        return "🟡"
    return "🔴"


def format_incident_box(
    *,
    incident_title: str,
    status_code: str,
    severity: str,
    confidence_percent: int,
    summary_lines: list[str],
    root_cause_headline: str,
    root_cause_body: str,
    possible_causes: list[str] | None = None,
    diagnostic_signature: str = "K8S_INCIDENT",
    evidence_lines: list[str] | None = None,
    timeline_lines: list[str] | None = None,
    next_steps: list[str] | None = None,
    width: int = 82,
) -> str:
    """Format an incident investigation report into a Unicode-bordered terminal box."""
    inner = max(60, width - 4)
    top = f"┌{'─' * (inner + 2)}┐"
    mid = f"├{'─' * (inner + 2)}┤"
    bot = f"└{'─' * (inner + 2)}┘"

    sev_upper = severity.upper()
    sev_dot = _severity_dot(severity)
    conf_pct = max(0, min(100, int(confidence_percent)))
    conf_dot = _confidence_dot(conf_pct)
    status_dot = "🟢" if status_code == "NO_INCIDENT_DETECTED" else sev_dot

    rows: list[str] = [
        top,
        _pad_cell("🔍 KUBERNETES INCIDENT INVESTIGATION", inner),
        mid,
        _pad_cell("", inner),
        *(
            _pad_cell(line, inner)
            for label, val in (
                ("INCIDENT", incident_title),
                ("STATUS", f"{status_dot} {status_code}"),
                ("SEVERITY", f"{sev_dot} {sev_upper}"),
                ("CONFIDENCE", f"{conf_dot} {conf_pct}%"),
            )
            for line in _wrap_labeled_field(label, val, inner)
        ),
        _pad_cell("", inner),
        mid,
        _pad_cell("SUMMARY", inner),
        _pad_cell("", inner),
    ]

    for block in summary_lines:
        for line in _wrap_block(block, inner):
            rows.append(_pad_cell(line, inner))
    rows.append(_pad_cell("", inner))

    rows.extend(
        [
            mid,
            _pad_cell("ROOT CAUSE", inner),
            _pad_cell("", inner),
        ]
    )
    for line in _wrap_block(root_cause_headline, inner):
        rows.append(_pad_cell(line, inner))
    rows.append(_pad_cell("", inner))
    for line in _wrap_block(root_cause_body, inner):
        rows.append(_pad_cell(line, inner))

    if possible_causes:
        rows.append(_pad_cell("", inner))
        rows.append(_pad_cell("Possible causes:", inner))
        for cause in possible_causes:
            for idx, line in enumerate(_wrap_block(cause, inner, indent="  ")):
                prefix = "• " if idx == 0 else "  "
                rows.append(_pad_cell(f"{prefix}{line.lstrip()}", inner))

    rows.append(_pad_cell("", inner))
    for line in _wrap_block(f"Diagnostic signature: {diagnostic_signature}", inner):
        rows.append(_pad_cell(line, inner))
    rows.append(_pad_cell("", inner))

    if evidence_lines:
        rows.extend([mid, _pad_cell("SUPPORTING EVIDENCE", inner), _pad_cell("", inner)])
        for item in evidence_lines:
            for line in _wrap_block(item, inner):
                rows.append(_pad_cell(line, inner))
        rows.append(_pad_cell("", inner))

    if timeline_lines:
        rows.extend([mid, _pad_cell("INCIDENT TIMELINE", inner), _pad_cell("", inner)])
        for item in timeline_lines:
            for line in _wrap_block(item, inner):
                rows.append(_pad_cell(line, inner))
        rows.append(_pad_cell("", inner))

    if next_steps:
        rows.extend([mid, _pad_cell("RECOMMENDED NEXT STEPS", inner), _pad_cell("", inner)])
        for idx, step in enumerate(next_steps, start=1):
            for line_idx, line in enumerate(_wrap_block(step, inner, indent="   ")):
                prefix = f"{idx}. " if line_idx == 0 else "   "
                rows.append(_pad_cell(f"{prefix}{line.lstrip()}", inner))
        rows.append(_pad_cell("", inner))

    rows.append(bot)
    return "\n".join(rows)


def render_box(report: InvestigationReport, width: int = 82) -> str:
    """Render an InvestigationReport in the boxed terminal incident card format."""
    top_finding = report.findings[0] if report.findings else None
    default_status, default_sig = (
        _CATEGORY_CODE_MAP.get(top_finding.category, ("INCIDENT_DETECTED", "K8S_INCIDENT"))
        if top_finding is not None
        else ("NO_INCIDENT_DETECTED", "K8S_NO_INCIDENT")
    )
    default_conf, _ = compute_confidence_score(
        ConfidenceSignals(
            has_finding=bool(report.findings),
            known_signature_match=any(
                f.category != "general_errors"
                or has_known_k8s_signature(f"{f.title} {f.root_cause}")
                for f in report.findings
            ),
            evidence_count=sum(len(f.evidence) for f in report.findings),
            timeline_count=len(report.timeline),
            corroborated_sources=max(
                len(report.log_summary.get("sources") or []),
                min(2, len(report.findings)),
            ),
            context_inspected=bool(report.investigation_steps),
            no_incident_verified=bool(report.log_summary.get("total_lines", 0) > 0),
        )
    )

    incident_title = report.incident_title or (
        top_finding.title if top_finding is not None else "No Incident Detected"
    )
    status_code = report.incident_status or default_status
    confidence_pct = (
        report.confidence_percent
        if report.confidence_percent is not None
        else default_conf
    )
    signature = report.diagnostic_signature or default_sig

    summary_lines = [report.executive_summary]
    if report.findings:
        detected = ", ".join(f.title for f in report.findings[:3])
        summary_lines.extend(["", "Detected condition(s):", f"  {detected}"])

    possible_causes = [
        f"{f.title}: {f.root_cause}" for f in report.findings[1:4]
    ] or None

    evidence_lines: list[str] = []
    for finding in report.findings:
        for ev in finding.evidence[:3]:
            ts_part = f" ({ev.timestamp})" if ev.timestamp else ""
            evidence_lines.append(f"[{ev.source}:L{ev.line_number}]{ts_part} {ev.relevance}")
            evidence_lines.append(f"  > {ev.excerpt}")

    timeline_lines = [
        f"{ev.timestamp + ' ' if ev.timestamp else ''}[{ev.source}:L{ev.line_number}] {ev.severity}: {ev.event}"
        for ev in report.timeline[:10]
    ]

    return format_incident_box(
        incident_title=incident_title,
        status_code=status_code,
        severity=report.overall_severity,
        confidence_percent=confidence_pct,
        summary_lines=summary_lines,
        root_cause_headline=top_finding.title if top_finding else "No Failure Signature Found",
        root_cause_body=report.primary_root_cause,
        possible_causes=possible_causes,
        diagnostic_signature=signature,
        evidence_lines=evidence_lines or None,
        timeline_lines=timeline_lines or None,
        next_steps=report.next_steps or None,
        width=width,
    )
