"""Unit tests for log parsing, indexing, and investigation tools."""

from __future__ import annotations

from pathlib import Path

import pytest

from k8s_investigator.log_tools import LogStore, build_investigation_tools


def test_parse_kubectl_json_and_klog_lines() -> None:
    raw = "\n".join(
        [
            "[api-0/app] 2026-12-13T10:00:00Z INFO Booting service",
            '{"ts":"2026-12-13T10:00:01Z","level":"error","pod":"worker-1","container":"sidecar","msg":"dial tcp 10.0.0.5:5432: connect: connection refused"}',
            "E1213 10:00:02.123456       1 pod_workers.go:1298] Error syncing pod: CrashLoopBackOff",
        ]
    )
    store = LogStore.from_text(raw, source="mixed.log")
    summary = store.summarize()

    assert summary["total_lines"] == 3
    assert summary["sources"] == ["mixed.log"]
    assert summary["level_counts"] == {"INFO": 1, "ERROR": 2}
    assert summary["pods"] == ["api-0", "worker-1"]
    assert summary["containers"] == ["app", "sidecar"]
    assert summary["time_range"] == {
        "start": "2026-12-13T10:00:00Z",
        "end": "1213 10:00:02.123456",
    }


def test_detect_patterns_and_search_with_context() -> None:
    raw = "\n".join(
        [
            "2026-12-13T10:00:00Z INFO Initializing worker",
            "2026-12-13T10:00:05Z WARN Memory pressure rising",
            "2026-12-13T10:00:09Z ERROR Container app terminated: OOMKilled (exit code 137)",
            "2026-12-13T10:00:10Z ERROR Back-off restarting failed container app: CrashLoopBackOff",
            '2026-12-13T10:00:12Z ERROR pods is forbidden: User "system:serviceaccount:default:app" cannot list resource "secrets"',
        ]
    )
    store = LogStore.from_text(raw, source="pod.log")

    patterns = store.detect_patterns()
    detected_names = {item["pattern"] for item in patterns["findings"]}
    assert {"oom_killed", "crash_loop_backoff", "rbac_auth_failure"}.issubset(detected_names)

    search_res = store.search("OOMKilled", context_lines=1)
    assert search_res["total_matches"] == 1
    match = search_res["matches"][0]
    assert match["line_number"] == 3
    assert [c["line_number"] for c in match["context"]] == [2, 3, 4]


def test_search_invalid_regex_and_window_clamping() -> None:
    lines = "\n".join(f"2026-12-13T10:00:{i:02d}Z INFO line {i}" for i in range(1, 150))
    store = LogStore.from_text(lines, source="big.log")

    bad = store.search("[unclosed", use_regex=True)
    assert "error" in bad
    assert bad["total_matches"] == 0

    window = store.get_window(start_line=1, end_line=200)
    assert window["start_line"] == 1
    assert window["end_line"] == 120
    assert len(window["lines"]) == 120


def test_from_files_and_directory_and_timeline(tmp_path: Path) -> None:
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    (log_dir / "a.log").write_text(
        "2026-12-13T09:00:00Z INFO ok\n2026-12-13T09:00:01Z WARN slow query\n",
        encoding="utf-8",
    )
    (log_dir / "b.log").write_text(
        "2026-12-13T09:00:02Z ERROR FailedMount: Unable to attach or mount volumes\n",
        encoding="utf-8",
    )

    store = LogStore.from_files([log_dir])
    assert store.total_lines == 3

    timeline_all = store.extract_timeline(include_warnings=True)
    assert timeline_all["event_count"] == 2

    timeline_err = store.extract_timeline(include_warnings=False)
    assert timeline_err["event_count"] == 1
    assert timeline_err["events"][0]["pattern"] == "volume_mount_failure"

    tools = {fn.__name__: fn for fn in build_investigation_tools(store)}
    assert set(tools.keys()) == {
        "summarize_logs",
        "detect_k8s_patterns",
        "search_logs",
        "get_log_window",
        "extract_timeline",
    }
    assert tools["summarize_logs"]()["total_lines"] == 3


def test_from_files_missing_path_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        LogStore.from_files([tmp_path / "does-not-exist.log"])


def test_from_files_skips_venv_and_binary_files(tmp_path: Path) -> None:
    log_dir = tmp_path / "bundle"
    (log_dir / ".venv" / "lib").mkdir(parents=True)
    (log_dir / ".venv" / "lib" / "noise.py").write_text("ERROR should be ignored\n", encoding="utf-8")
    (log_dir / "diagram.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (log_dir / "pod.log").write_text("2026-12-14T10:00:00Z ERROR ImagePullBackOff\n", encoding="utf-8")

    store = LogStore.from_files([log_dir])
    assert store.total_lines == 1
    assert store.summarize()["sources"] == [str(log_dir / "pod.log")]
