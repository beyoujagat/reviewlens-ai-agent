"""Programmatic Phase 6 constraint audit checks against problemStatement and eval gates."""

from __future__ import annotations

import ast
import json
import re
from collections.abc import Sequence
from pathlib import Path

from pydantic import BaseModel

from src.models import DeliveryReceipt, SanitizedReview, VerifiedPulse
from src.sanitize.filter import MIN_QUOTE_WORDS
from src.sanitize.pii import contains_pii
from src.verify.checks import normalize_quote_text
from src.verify.render import count_words

_FORBIDDEN_GOOGLE_IMPORT_PREFIXES = (
    "googleapiclient",
    "google.oauth2",
    "google_auth_oauthlib",
    "google_auth_httplib2",
)
_FORBIDDEN_WORKSPACE_URL_RE = re.compile(
    r"https?://(?:docs|gmail|sheets|drive)\.googleapis\.com|googleapis\.com/(?:gmail|drive|docs)",
    re.IGNORECASE,
)


class AuditCheck(BaseModel):
    """Single deterministic compliance assertion in a Phase 6 run audit."""

    gate_id: str
    description: str
    passed: bool
    detail: str


class AuditReport(BaseModel):
    """Complete Phase 6 audit report for a run artifact directory."""

    run_id: str
    passed: bool
    checks: list[AuditCheck]


def check_mcp_only_codebase(src_root: Path) -> AuditCheck:
    """Verify src/ contains no direct Google Docs/Gmail REST or OAuth client usage."""
    offending_files: list[str] = []
    for py_file in sorted(src_root.rglob("*.py")):
        content = py_file.read_text(encoding="utf-8")
        if _FORBIDDEN_WORKSPACE_URL_RE.search(content):
            offending_files.append(str(py_file.relative_to(src_root)))
            continue
        tree = ast.parse(content, filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            else:
                continue
            if any(name.startswith(_FORBIDDEN_GOOGLE_IMPORT_PREFIXES) for name in names):
                offending_files.append(str(py_file.relative_to(src_root)))
                break

    passed = len(offending_files) == 0
    detail = (
        "Zero direct Google Docs/Gmail REST or OAuth client imports in src/."
        if passed
        else f"Forbidden direct Google API reference(s) in: {', '.join(offending_files)}"
    )
    return AuditCheck(
        gate_id="G-08",
        description="Google Docs & Gmail integrated strictly via MCP (no direct Google REST/OAuth)",
        passed=passed,
        detail=detail,
    )


def audit_run_artifacts(
    run_dir: Path,
    *,
    source_reviews: Sequence[SanitizedReview] | None = None,
    src_root: Path | None = None,
) -> AuditReport:
    """Audit persisted run artifacts against all problemStatement.md & eval.md Tier-1 gates."""
    pulse = VerifiedPulse.model_validate_json((run_dir / "pulse.json").read_text(encoding="utf-8"))
    pulse_md = (run_dir / "pulse.md").read_text(encoding="utf-8").strip()
    themes_data = json.loads((run_dir / "themes.json").read_text(encoding="utf-8"))
    receipt = DeliveryReceipt.model_validate_json(
        (run_dir / "receipt.json").read_text(encoding="utf-8")
    )

    checks: list[AuditCheck] = []

    window_days = (pulse.window_end - pulse.window_start).days
    window_ok = 56 <= window_days <= 84
    checks.append(
        AuditCheck(
            gate_id="G-04",
            description="Rolling window is 8-12 weeks (56-84 days)",
            passed=window_ok,
            detail=f"{pulse.window_start} to {pulse.window_end} ({window_days} days)",
        )
    )

    theme_count_ok = (
        1 <= len(pulse.all_themes) <= 5
        and len(pulse.top_themes) == min(3, len(pulse.all_themes))
        and sum(t.review_count for t in pulse.all_themes) == pulse.total_reviews_analyzed
        and len(themes_data.get("all_themes", [])) == len(pulse.all_themes)
    )
    checks.append(
        AuditCheck(
            gate_id="G-05",
            description="At most 5 themes clustered, Top 3 highlighted, exact review counts",
            passed=theme_count_ok,
            detail=(
                f"all_themes={len(pulse.all_themes)}, top_themes={len(pulse.top_themes)}, "
                f"classified_sum={sum(t.review_count for t in pulse.all_themes)}/"
                f"{pulse.total_reviews_analyzed}"
            ),
        )
    )

    valid_theme_ids = {t.theme_id for t in pulse.all_themes}
    actions_ok = (
        len(pulse.action_ideas) == 3
        and all(a.theme_id in valid_theme_ids for a in pulse.action_ideas)
    )
    checks.append(
        AuditCheck(
            gate_id="G-05b",
            description="3 concrete action ideas grounded in clustered themes",
            passed=actions_ok,
            detail=f"action_ideas={len(pulse.action_ideas)}",
        )
    )

    distinct_ids = {q.review_id for q in pulse.quotes}
    quotes_len_ok = len(pulse.quotes) == 3 and len(distinct_ids) == 3 and all(
        len(normalize_quote_text(q.verbatim_text).split()) >= MIN_QUOTE_WORDS
        for q in pulse.quotes
    )
    verbatim_ok = quotes_len_ok
    quote_detail = f"quotes={len(pulse.quotes)}, distinct_ids={len(distinct_ids)}"
    if source_reviews is not None:
        by_id = {r.review_id: r for r in source_reviews}
        missing = [
            q.review_id
            for q in pulse.quotes
            if q.review_id not in by_id
            or normalize_quote_text(q.verbatim_text)
            not in normalize_quote_text(by_id[q.review_id].text)
        ]
        verbatim_ok = verbatim_ok and len(missing) == 0
        if missing:
            quote_detail += f", non_verbatim={missing}"
        else:
            quote_detail += ", 3/3 confirmed in source reviews"
    checks.append(
        AuditCheck(
            gate_id="G-06",
            description="3 distinct verbatim user quotes (>= 4 words each)",
            passed=verbatim_ok,
            detail=quote_detail,
        )
    )

    actual_words = count_words(pulse_md)
    word_ok = actual_words <= 250 and actual_words == pulse.word_count
    checks.append(
        AuditCheck(
            gate_id="G-07",
            description="Rendered note word count <= 250 words",
            passed=word_ok,
            detail=f"word_count={actual_words}/250",
        )
    )

    pii_hits = contains_pii(pulse_md)
    for t in pulse.all_themes:
        pii_hits.extend(contains_pii(f"{t.label} {t.summary}"))
    pii_ok = len(pii_hits) == 0
    checks.append(
        AuditCheck(
            gate_id="G-02",
            description="Zero PII in rendered note and theme summaries",
            passed=pii_ok,
            detail="0 PII matches" if pii_ok else f"Detected PII rules: {sorted(set(pii_hits))}",
        )
    )

    if src_root is not None:
        checks.append(check_mcp_only_codebase(src_root))

    delivery_ok = receipt.dry_run or (
        receipt.status == "delivered"
        and bool(receipt.doc_url)
        and bool(receipt.gmail_draft_id)
    )
    checks.append(
        AuditCheck(
            gate_id="G-08b",
            description="Receipt reflects valid dry-run or full Docs + Gmail Draft delivery",
            passed=delivery_ok,
            detail=(
                f"status={receipt.status}, dry_run={receipt.dry_run}, "
                f"doc_url={receipt.doc_url}, gmail_draft_id={receipt.gmail_draft_id}"
            ),
        )
    )

    return AuditReport(
        run_id=receipt.run_id,
        passed=all(c.passed for c in checks),
        checks=checks,
    )
