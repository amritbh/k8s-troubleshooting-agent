"""Log ingestion, indexing, and evidence-extraction tools for Kubernetes logs."""

from __future__ import annotations

import json
import os
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Sequence

_ISO_TS_RE = re.compile(
    r"(?P<ts>\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)"
)
_KLOG_TS_RE = re.compile(
    r"^(?P<klevel>[IWEF])(?P<ts>\d{4}\s+\d{2}:\d{2}:\d{2}\.\d+)"
)
_POD_CONTAINER_RE = re.compile(
    r"^\[(?P<pod>[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?)/(?P<container>[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?)\]\s*"
)
_LEVEL_RE = re.compile(
    r"\b(?P<level>FATAL|PANIC|CRITICAL|ERROR|ERR|WARN|WARNING|INFO|DEBUG|TRACE)\b",
    re.IGNORECASE,
)

_KLOG_LEVEL_MAP = {
    "I": "INFO",
    "W": "WARN",
    "E": "ERROR",
    "F": "FATAL",
}

_SEVERITY_RANK = {
    "critical": 0,
    "high": 1,
    "medium": 2,
    "low": 3,
}


@dataclass(frozen=True)
class LogEntry:
    """Single indexed log line with optional parsed metadata."""

    line_number: int
    source: str
    raw: str
    timestamp: str | None
    level: str | None
    pod: str | None
    container: str | None
    message: str


@dataclass(frozen=True)
class PatternSpec:
    """Declarative Kubernetes or runtime failure signature."""

    name: str
    category: str
    severity: str
    description: str
    regex: re.Pattern[str]


K8S_PATTERNS: tuple[PatternSpec, ...] = (
    PatternSpec(
        name="oom_killed",
        category="memory",
        severity="critical",
        description="Container ran out of memory (OOMKilled / exit code 137).",
        regex=re.compile(
            r"OOMKilled|Out of memory|Killed process \d+|exit code 137|Cannot allocate memory",
            re.IGNORECASE,
        ),
    ),
    PatternSpec(
        name="crash_loop_backoff",
        category="lifecycle",
        severity="critical",
        description="Pod is repeatedly crashing and entering CrashLoopBackOff.",
        regex=re.compile(
            r"CrashLoopBackOff|Back-off restarting failed container",
            re.IGNORECASE,
        ),
    ),
    PatternSpec(
        name="image_pull_failure",
        category="image",
        severity="high",
        description="Kubernetes failed to pull the container image.",
        regex=re.compile(
            r"ImagePullBackOff|ErrImagePull|Failed to pull image|manifest unknown|pull access denied|Back-off pulling image",
            re.IGNORECASE,
        ),
    ),
    PatternSpec(
        name="container_config_error",
        category="config",
        severity="high",
        description="Missing Secret, ConfigMap, or invalid container configuration.",
        regex=re.compile(
            r'CreateContainerConfigError|CreateContainerError|secret "[^"]+" not found|configmap "[^"]+" not found',
            re.IGNORECASE,
        ),
    ),
    PatternSpec(
        name="probe_failure",
        category="healthcheck",
        severity="high",
        description="Readiness, liveness, or startup probe failed.",
        regex=re.compile(
            r"(?:Readiness|Liveness|Startup) probe failed|\bUnhealthy\b",
            re.IGNORECASE,
        ),
    ),
    PatternSpec(
        name="pod_eviction_or_pressure",
        category="node_resources",
        severity="critical",
        description="Pod evicted or node experienced memory, disk, or PID pressure.",
        regex=re.compile(
            r"\bEvicted\b|DiskPressure|MemoryPressure|PIDPressure|The node was low on resource|ephemeral-storage",
            re.IGNORECASE,
        ),
    ),
    PatternSpec(
        name="scheduling_failure",
        category="scheduling",
        severity="high",
        description="Scheduler could not place the pod onto a node.",
        regex=re.compile(
            r"FailedScheduling|Insufficient cpu|Insufficient memory|untolerated taint|node affinity|0/\d+ nodes are available",
            re.IGNORECASE,
        ),
    ),
    PatternSpec(
        name="network_dns_failure",
        category="networking",
        severity="high",
        description="Network connection refusal, timeout, or DNS resolution failure.",
        regex=re.compile(
            r"connection refused|i/o timeout|dial tcp .* timeout|NXDOMAIN|no such host|Temporary failure in name resolution|context deadline exceeded",
            re.IGNORECASE,
        ),
    ),
    PatternSpec(
        name="rbac_auth_failure",
        category="auth_rbac",
        severity="high",
        description="Kubernetes API RBAC authorization or authentication failure.",
        regex=re.compile(
            r'is forbidden:|User "[^"]+" cannot|\bUnauthorized\b|403 Forbidden|\bRBAC\b',
            re.IGNORECASE,
        ),
    ),
    PatternSpec(
        name="tls_cert_error",
        category="tls",
        severity="high",
        description="TLS handshake or X.509 certificate validation failure.",
        regex=re.compile(
            r"x509:|certificate has expired|certificate signed by unknown authority|tls:\s",
            re.IGNORECASE,
        ),
    ),
    PatternSpec(
        name="volume_mount_failure",
        category="storage",
        severity="high",
        description="PersistentVolume attach or mount failure.",
        regex=re.compile(
            r"FailedMount|FailedAttachVolume|Unable to attach or mount volumes|Multi-Attach error|already exclusively attached",
            re.IGNORECASE,
        ),
    ),
    PatternSpec(
        name="runtime_panic_or_exception",
        category="application_crash",
        severity="critical",
        description="Application panic, fatal error, or unhandled exception.",
        regex=re.compile(
            r"\bpanic:|Traceback \(most recent call last\)|\bFATAL:|Segmentation fault|\bSIGSEGV\b|UnhandledPromiseRejection",
            re.IGNORECASE,
        ),
    ),
)


def _normalize_level(raw_level: str | None) -> str | None:
    if not raw_level:
        return None
    upper = raw_level.upper()
    if upper == "ERR":
        return "ERROR"
    if upper == "WARNING":
        return "WARN"
    if upper == "CRITICAL":
        return "FATAL"
    return upper


def _parse_log_line(line_number: int, source: str, raw: str) -> LogEntry:
    """Parse common JSON, klog, and kubectl-prefixed log lines."""
    stripped = raw.rstrip("\r\n")
    timestamp: str | None = None
    level: str | None = None
    pod: str | None = None
    container: str | None = None
    message = stripped

    if stripped.startswith("{") and stripped.endswith("}"):
        try:
            payload = json.loads(stripped)
            if isinstance(payload, dict):
                ts_val = payload.get("timestamp") or payload.get("time") or payload.get("ts")
                lvl_val = payload.get("level") or payload.get("severity")
                pod_val = payload.get("pod") or payload.get("pod_name")
                container_val = payload.get("container") or payload.get("container_name")
                msg_val = payload.get("message") or payload.get("msg") or payload.get("error")
                timestamp = str(ts_val) if ts_val is not None else None
                level = _normalize_level(str(lvl_val)) if lvl_val is not None else None
                pod = str(pod_val) if pod_val is not None else None
                container = str(container_val) if container_val is not None else None
                if msg_val is not None:
                    message = str(msg_val)
                return LogEntry(
                    line_number=line_number,
                    source=source,
                    raw=stripped,
                    timestamp=timestamp,
                    level=level,
                    pod=pod,
                    container=container,
                    message=message,
                )
        except json.JSONDecodeError:
            pass

    pod_match = _POD_CONTAINER_RE.match(stripped)
    rest = stripped
    if pod_match:
        pod = pod_match.group("pod")
        container = pod_match.group("container")
        rest = stripped[pod_match.end() :]

    klog_match = _KLOG_TS_RE.match(rest)
    if klog_match:
        level = _KLOG_LEVEL_MAP.get(klog_match.group("klevel"))
        timestamp = klog_match.group("ts")
    else:
        ts_match = _ISO_TS_RE.search(rest)
        if ts_match:
            timestamp = ts_match.group("ts")

    if level is None:
        lvl_match = _LEVEL_RE.search(rest)
        if lvl_match:
            level = _normalize_level(lvl_match.group("level"))

    return LogEntry(
        line_number=line_number,
        source=source,
        raw=stripped,
        timestamp=timestamp,
        level=level,
        pod=pod,
        container=container,
        message=rest,
    )


_SKIP_DIR_NAMES = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".venv",
        "venv",
        "env",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".terraform",
        "node_modules",
    }
)
_BINARY_EXTENSIONS = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".ico",
        ".pdf",
        ".pyc",
        ".pyo",
        ".so",
        ".dylib",
        ".dll",
        ".exe",
        ".bin",
        ".whl",
        ".zip",
        ".tar",
        ".gz",
        ".bz2",
        ".xz",
    }
)
MAX_LOG_FILES = 200
MAX_TOTAL_LOG_BYTES = 20 * 1024 * 1024


def _collect_directory_log_files(directory: Path) -> list[Path]:
    """Collect candidate text/log files under a directory while skipping env/binary trees."""
    collected: list[Path] = []
    for root, dirnames, filenames in os.walk(directory):
        dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_DIR_NAMES)
        root_path = Path(root)
        for filename in sorted(filenames):
            candidate = root_path / filename
            if candidate.suffix.lower() in _BINARY_EXTENSIONS:
                continue
            collected.append(candidate)
    return collected


class LogStore:
    """In-memory indexed store of Kubernetes log lines."""

    def __init__(self, entries: Sequence[LogEntry]) -> None:
        self.entries: tuple[LogEntry, ...] = tuple(entries)

    @classmethod
    def from_text(cls, text: str, source: str = "stdin") -> LogStore:
        """Build a LogStore from raw multi-line log text."""
        lines = text.splitlines()
        entries = [_parse_log_line(idx + 1, source, line) for idx, line in enumerate(lines)]
        return cls(entries)

    @classmethod
    def from_files(cls, paths: Sequence[Path | str]) -> LogStore:
        """Build a LogStore from one or more log files or directories."""
        resolved_files: list[Path] = []
        for item in paths:
            path = Path(item)
            if not path.exists():
                raise FileNotFoundError(f"Log path does not exist: {path}")
            if path.is_dir():
                resolved_files.extend(_collect_directory_log_files(path))
            else:
                resolved_files.append(path)

        if not resolved_files:
            raise ValueError("No log files found in the provided path(s).")
        if len(resolved_files) > MAX_LOG_FILES:
            raise ValueError(
                f"Too many files ({len(resolved_files)} > {MAX_LOG_FILES}); "
                "pass a specific log file or dedicated logs subdirectory."
            )

        total_bytes = sum(file_path.stat().st_size for file_path in resolved_files)
        if total_bytes > MAX_TOTAL_LOG_BYTES:
            raise ValueError(
                f"Log input size ({total_bytes} bytes) exceeds limit "
                f"({MAX_TOTAL_LOG_BYTES} bytes); pass a narrower log file or tail window."
            )

        entries: list[LogEntry] = []
        line_number = 1
        for file_path in resolved_files:
            content = file_path.read_text(encoding="utf-8", errors="replace")
            for line in content.splitlines():
                entries.append(_parse_log_line(line_number, str(file_path), line))
                line_number += 1
        return cls(entries)

    @property
    def total_lines(self) -> int:
        return len(self.entries)

    def to_records(self) -> list[dict[str, Any]]:
        """Serialize entries into JSON-safe dictionaries for session state."""
        return [
            {
                "line_number": e.line_number,
                "source": e.source,
                "raw": e.raw,
                "timestamp": e.timestamp,
                "level": e.level,
                "pod": e.pod,
                "container": e.container,
                "message": e.message,
            }
            for e in self.entries
        ]

    @classmethod
    def from_records(cls, records: Sequence[dict[str, Any]]) -> LogStore:
        """Rehydrate a LogStore from serialized entry dictionaries."""
        entries = [
            LogEntry(
                line_number=int(r["line_number"]),
                source=str(r["source"]),
                raw=str(r["raw"]),
                timestamp=r.get("timestamp"),
                level=r.get("level"),
                pod=r.get("pod"),
                container=r.get("container"),
                message=str(r.get("message", r["raw"])),
            )
            for r in records
        ]
        return cls(entries)

    def summarize(self) -> dict[str, Any]:
        """Return high-level log metadata, counts, and time span."""
        if not self.entries:
            return {
                "total_lines": 0,
                "sources": [],
                "time_range": None,
                "level_counts": {},
                "pods": [],
                "containers": [],
            }

        sources = list(dict.fromkeys(e.source for e in self.entries))
        timestamps = [e.timestamp for e in self.entries if e.timestamp]
        level_counts = Counter(e.level for e in self.entries if e.level)
        pods = sorted({e.pod for e in self.entries if e.pod})
        containers = sorted({e.container for e in self.entries if e.container})

        return {
            "total_lines": self.total_lines,
            "sources": sources,
            "time_range": (
                {"start": timestamps[0], "end": timestamps[-1]} if timestamps else None
            ),
            "level_counts": dict(level_counts),
            "pods": pods,
            "containers": containers,
        }

    def detect_patterns(self, max_matches_per_pattern: int = 10) -> dict[str, Any]:
        """Scan all log lines against known Kubernetes failure patterns."""
        max_matches = max(1, min(max_matches_per_pattern, 50))
        matched_patterns: list[dict[str, Any]] = []

        for spec in K8S_PATTERNS:
            hits: list[dict[str, Any]] = []
            total_hits = 0
            for entry in self.entries:
                if spec.regex.search(entry.raw):
                    total_hits += 1
                    if len(hits) < max_matches:
                        hits.append(
                            {
                                "line_number": entry.line_number,
                                "source": entry.source,
                                "timestamp": entry.timestamp,
                                "excerpt": entry.raw,
                            }
                        )
            if total_hits > 0:
                matched_patterns.append(
                    {
                        "pattern": spec.name,
                        "category": spec.category,
                        "severity": spec.severity,
                        "description": spec.description,
                        "match_count": total_hits,
                        "matches": hits,
                    }
                )

        matched_patterns.sort(
            key=lambda item: (_SEVERITY_RANK.get(item["severity"], 99), -item["match_count"])
        )
        return {
            "patterns_detected": len(matched_patterns),
            "findings": matched_patterns,
        }

    def search(
        self,
        query: str,
        use_regex: bool = False,
        case_sensitive: bool = False,
        context_lines: int = 1,
        max_results: int = 25,
    ) -> dict[str, Any]:
        """Search logs by keyword or regex and return matching lines with context."""
        if not query:
            return {"query": query, "total_matches": 0, "matches": []}

        flags = 0 if case_sensitive else re.IGNORECASE
        try:
            pattern = re.compile(query if use_regex else re.escape(query), flags)
        except re.error as exc:
            return {"query": query, "error": f"Invalid regex: {exc}", "total_matches": 0, "matches": []}

        ctx = max(0, min(context_lines, 5))
        cap = max(1, min(max_results, 100))
        matches: list[dict[str, Any]] = []
        total_matches = 0

        for idx, entry in enumerate(self.entries):
            if pattern.search(entry.raw):
                total_matches += 1
                if len(matches) < cap:
                    start = max(0, idx - ctx)
                    end = min(len(self.entries), idx + ctx + 1)
                    matches.append(
                        {
                            "line_number": entry.line_number,
                            "source": entry.source,
                            "timestamp": entry.timestamp,
                            "line": entry.raw,
                            "context": [
                                {
                                    "line_number": self.entries[i].line_number,
                                    "line": self.entries[i].raw,
                                }
                                for i in range(start, end)
                            ],
                        }
                    )

        return {
            "query": query,
            "total_matches": total_matches,
            "returned": len(matches),
            "matches": matches,
        }

    def get_window(self, start_line: int, end_line: int) -> dict[str, Any]:
        """Retrieve a contiguous range of 1-based log lines (capped at 120 lines)."""
        if not self.entries:
            return {"start_line": 0, "end_line": 0, "lines": []}

        start = max(1, start_line)
        end = min(self.total_lines, max(start, end_line))
        if end - start + 1 > 120:
            end = start + 119

        slice_entries = self.entries[start - 1 : end]
        return {
            "start_line": start,
            "end_line": end,
            "total_lines_in_store": self.total_lines,
            "lines": [
                {
                    "line_number": e.line_number,
                    "source": e.source,
                    "timestamp": e.timestamp,
                    "level": e.level,
                    "line": e.raw,
                }
                for e in slice_entries
            ],
        }

    def extract_timeline(
        self, include_warnings: bool = True, max_events: int = 40
    ) -> dict[str, Any]:
        """Extract chronological error/warning/state-transition events with line numbers."""
        target_levels = {"FATAL", "PANIC", "ERROR"}
        if include_warnings:
            target_levels.add("WARN")

        cap = max(1, min(max_events, 100))
        events: list[dict[str, Any]] = []
        seen_lines: set[int] = set()

        for entry in self.entries:
            is_target_level = entry.level in target_levels
            matched_pattern = next(
                (spec.name for spec in K8S_PATTERNS if spec.regex.search(entry.raw)),
                None,
            )
            if is_target_level or matched_pattern is not None:
                if entry.line_number in seen_lines:
                    continue
                seen_lines.add(entry.line_number)
                events.append(
                    {
                        "line_number": entry.line_number,
                        "source": entry.source,
                        "timestamp": entry.timestamp,
                        "level": entry.level or "EVENT",
                        "pattern": matched_pattern,
                        "excerpt": entry.raw,
                    }
                )
                if len(events) >= cap:
                    break

        return {
            "event_count": len(events),
            "events": events,
        }


def build_investigation_tools(store: LogStore) -> list[Callable[..., dict[str, Any]]]:
    """Create bound investigation tool functions for an LLM agent session."""

    def summarize_logs() -> dict[str, Any]:
        """Return an overview of the ingested logs: line count, sources, time span, log levels, pods, and containers."""
        return store.summarize()

    def detect_k8s_patterns(max_matches_per_pattern: int = 10) -> dict[str, Any]:
        """Scan the logs for known Kubernetes and runtime failure signatures (OOMKilled, CrashLoopBackOff, ImagePullBackOff, probe failures, DNS/network errors, RBAC, etc.) and return matching line numbers and verbatim excerpts."""
        return store.detect_patterns(max_matches_per_pattern=max_matches_per_pattern)

    def search_logs(
        query: str,
        use_regex: bool = False,
        case_sensitive: bool = False,
        context_lines: int = 1,
        max_results: int = 25,
    ) -> dict[str, Any]:
        """Search the logs for a keyword or regular expression and return matching line numbers, lines, and surrounding context."""
        return store.search(
            query=query,
            use_regex=use_regex,
            case_sensitive=case_sensitive,
            context_lines=context_lines,
            max_results=max_results,
        )

    def get_log_window(start_line: int, end_line: int) -> dict[str, Any]:
        """Read verbatim log lines between 1-based start_line and end_line (up to 120 lines per call) to inspect stack traces or surrounding context."""
        return store.get_window(start_line=start_line, end_line=end_line)

    def extract_timeline(
        include_warnings: bool = True, max_events: int = 40
    ) -> dict[str, Any]:
        """Extract a chronological sequence of errors, warnings, and Kubernetes state-transition events with exact line numbers."""
        return store.extract_timeline(
            include_warnings=include_warnings, max_events=max_events
        )

    return [
        summarize_logs,
        detect_k8s_patterns,
        search_logs,
        get_log_window,
        extract_timeline,
    ]
