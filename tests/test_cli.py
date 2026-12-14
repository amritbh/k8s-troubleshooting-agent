"""CLI end-to-end tests."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from k8s_investigator.cli import main

EXAMPLES_DIR = Path(__file__).resolve().parent.parent / "examples"


def test_cli_offline_box_markdown_and_json_output(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    log_file = EXAMPLES_DIR / "oom_crashloop.log"
    exit_code = main([str(log_file), "--offline", "--verbose"])
    assert exit_code == 0

    captured = capsys.readouterr()
    assert "KUBERNETES INCIDENT INVESTIGATION" in captured.out
    assert "INCIDENT_OOM_KILLED" in captured.out
    assert "Diagnostic signature: K8S_OOM_KILLED" in captured.out
    assert "[step 1]" in captured.err

    exit_code_md = main([str(log_file), "--offline", "--format", "markdown"])
    assert exit_code_md == 0
    captured_md = capsys.readouterr()
    assert "# Kubernetes Log Investigation Report" in captured_md.out
    assert "OOMKilled" in captured_md.out

    out_json = tmp_path / "report.json"
    exit_code_json = main(
        [str(log_file), "--offline", "--format", "json", "--output", str(out_json)]
    )
    assert exit_code_json == 0
    payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert payload["mode"] == "offline"
    assert payload["overall_severity"] == "critical"
    assert len(payload["findings"]) >= 2


def test_cli_stdin_input(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake_stdin = io.StringIO(
        "2026-12-13T12:00:00Z ERROR ImagePullBackOff pulling ghcr.io/org/app:bad\n"
    )
    monkeypatch.setattr("sys.stdin", fake_stdin)

    exit_code = main(["-", "--offline"])
    assert exit_code == 0
    captured = capsys.readouterr()
    assert "ImagePullBackOff" in captured.out


def test_cli_missing_file_and_missing_credentials(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main([str(tmp_path / "nope.log"), "--offline"]) == 2
    assert "Error:" in capsys.readouterr().err

    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_GENAI_USE_VERTEXAI", raising=False)
    assert main([str(EXAMPLES_DIR / "oom_crashloop.log")]) == 1
    assert "No Gemini credentials configured" in capsys.readouterr().err
