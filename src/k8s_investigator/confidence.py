"""Deterministic, evidence-weighted confidence scoring for Kubernetes investigations."""

from __future__ import annotations

from dataclasses import dataclass

_KNOWN_K8S_REASONS = (
    "oomkilled",
    "crashloopbackoff",
    "imagepullbackoff",
    "errimagepull",
    "createcontainerconfigerror",
    "createcontainererror",
    "failedscheduling",
    "failedmount",
    "failedattachvolume",
    "evicted",
    "unhealthy",
    "forbidden",
    "x509",
    "nxdomain",
    "connection refused",
)


@dataclass(frozen=True)
class ConfidenceSignals:
    """Observed diagnostic signals used to compute investigation confidence."""

    has_finding: bool = False
    known_signature_match: bool = False
    evidence_count: int = 0
    timeline_count: int = 0
    corroborated_sources: int = 0
    context_inspected: bool = False
    no_incident_verified: bool = False


def has_known_k8s_signature(text: str) -> bool:
    """Return True if text references a recognized Kubernetes failure signature."""
    lower = text.lower()
    return any(sig in lower for sig in _KNOWN_K8S_REASONS)


def compute_confidence_score(signals: ConfidenceSignals) -> tuple[int, str]:
    """Compute a deterministic 0..98 confidence score and a transparent breakdown."""
    if not signals.has_finding:
        if signals.no_incident_verified:
            score = 65
            parts = ["base(verified_clean)=65"]
            if signals.corroborated_sources >= 2:
                score += 10
                parts.append("multi_source=+10")
            if signals.context_inspected:
                score += 10
                parts.append("inspected=+10")
            score = min(92, score)
            return score, " ".join(parts) + f" => {score}%"
        return 25, "insufficient_evidence=25 => 25%"

    score = 40
    parts = ["base=40"]

    if signals.known_signature_match:
        score += 25
        parts.append("known_signature=+25")
    else:
        score += 10
        parts.append("unclassified_error=+10")

    ev_points = min(max(0, signals.evidence_count), 3) * 5
    if ev_points:
        score += ev_points
        parts.append(f"evidence({signals.evidence_count})=+{ev_points}")

    if signals.timeline_count >= 2:
        score += 8
        parts.append(f"timeline({signals.timeline_count})=+8")
    elif signals.timeline_count == 1:
        score += 4
        parts.append("timeline(1)=+4")

    src_points = min(max(0, signals.corroborated_sources), 2) * 5
    if src_points:
        score += src_points
        parts.append(f"sources({signals.corroborated_sources})=+{src_points}")

    final = max(15, min(98, score))
    return final, " ".join(parts) + f" => {final}%"
