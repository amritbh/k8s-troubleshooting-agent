"""Unit tests for deterministic evidence-weighted confidence scoring."""

from __future__ import annotations

from k8s_investigator.confidence import (
    ConfidenceSignals,
    compute_confidence_score,
    has_known_k8s_signature,
)


def test_confidence_insufficient_and_verified_clean() -> None:
    score_empty, breakdown_empty = compute_confidence_score(ConfidenceSignals())
    assert score_empty == 25
    assert "insufficient_evidence=25" in breakdown_empty

    score_clean, breakdown_clean = compute_confidence_score(
        ConfidenceSignals(
            has_finding=False,
            corroborated_sources=2,
            context_inspected=True,
            no_incident_verified=True,
        )
    )
    assert score_clean == 85
    assert "base(verified_clean)=65" in breakdown_clean


def test_confidence_known_vs_unclassified_findings() -> None:
    score_unclassified, _ = compute_confidence_score(
        ConfidenceSignals(
            has_finding=True,
            known_signature_match=False,
            evidence_count=1,
            timeline_count=1,
            corroborated_sources=1,
        )
    )
    assert score_unclassified == 64

    score_known, breakdown_known = compute_confidence_score(
        ConfidenceSignals(
            has_finding=True,
            known_signature_match=True,
            evidence_count=5,
            timeline_count=6,
            corroborated_sources=4,
        )
    )
    assert score_known == 98
    assert "known_signature=+25" in breakdown_known


def test_has_known_k8s_signature() -> None:
    assert has_known_k8s_signature("Container terminated with OOMKilled")
    assert has_known_k8s_signature("Waiting: ImagePullBackOff")
    assert not has_known_k8s_signature("NullPointerException in checkout handler")
