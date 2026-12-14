"""Structured data models and Markdown renderer for investigation reports."""

from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, Field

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
                        f"- `{ev.source}:L{ev.line_number}`{ts_part} — {ev.relevance}"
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
