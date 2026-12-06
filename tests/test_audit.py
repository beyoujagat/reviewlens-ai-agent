"""Tests for Phase 6 constraint audit checks across run artifacts and codebase."""

from __future__ import annotations

from pathlib import Path

from src.analyze import MockLLMClient
from src.cli import run_cli
from src.verify import audit_run_artifacts, check_mcp_only_codebase
from tests.test_pipeline_dry_run import _build_happy_handler

REPO_ROOT = Path(__file__).resolve().parent.parent
FIXTURES_DIR = REPO_ROOT / "tests" / "fixtures"


def test_codebase_uses_mcp_only_without_direct_google_apis() -> None:
    check = check_mcp_only_codebase(REPO_ROOT / "src")
    assert check.passed is True


def test_audit_run_artifacts_passes_on_dry_run_fixture(tmp_path: Path) -> None:
    llm = MockLLMClient(handler=_build_happy_handler())
    receipt = run_cli(
        [
            "--from-export",
            str(FIXTURES_DIR / "sample_reviews.json"),
            "--run-date",
            "2026-12-05",
            "--dry-run",
            "--artifacts-dir",
            str(tmp_path),
        ],
        llm_client=llm,
    )

    run_dir = tmp_path / "runs" / receipt.run_id
    report = audit_run_artifacts(run_dir, src_root=REPO_ROOT / "src")
    assert report.passed is True
    assert all(c.passed for c in report.checks)


def test_audit_run_artifacts_catches_pii_or_word_limit_tampering(tmp_path: Path) -> None:
    llm = MockLLMClient(handler=_build_happy_handler())
    receipt = run_cli(
        [
            "--from-export",
            str(FIXTURES_DIR / "sample_reviews.json"),
            "--run-date",
            "2026-12-05",
            "--dry-run",
            "--artifacts-dir",
            str(tmp_path),
        ],
        llm_client=llm,
    )
    run_dir = tmp_path / "runs" / receipt.run_id
    (run_dir / "pulse.md").write_text("Leaked phone +91 9876543210\n", encoding="utf-8")

    report = audit_run_artifacts(run_dir, src_root=REPO_ROOT / "src")
    assert report.passed is False
    failed_ids = {c.gate_id for c in report.checks if not c.passed}
    assert "G-02" in failed_ids
    assert "G-07" in failed_ids
