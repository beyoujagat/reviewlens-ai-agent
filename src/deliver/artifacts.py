"""Run artifact persistence, duplicate-run guard, and idempotent Stage 5 delivery."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
from collections.abc import Callable
from pathlib import Path

from src.config import AppSettings
from src.deliver.email_body import compose_email_body, compose_email_subject
from src.deliver.ports import DeliveryError, DocsPort, DuplicateDeliveryError, GmailPort
from src.models import DeliveryReceipt, VerifiedPulse
from src.verify import render_google_doc_pulse


def generate_run_id(pulse: VerifiedPulse) -> str:
    """Build deterministic ``YYYY-MM-DD_<short_hash>`` identifier for a verified pulse."""
    payload = f"{pulse.window_start.isoformat()}|{pulse.window_end.isoformat()}|{pulse.rendered_note}"
    short_hash = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:8]
    return f"{pulse.window_end.isoformat()}_{short_hash}"


def save_pulse_artifacts(pulse: VerifiedPulse, run_dir: Path) -> None:
    """Persist ``pulse.json``, ``pulse.md``, and ``themes.json`` before MCP delivery."""
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "pulse.json").write_text(pulse.model_dump_json(indent=2), encoding="utf-8")
    (run_dir / "pulse.md").write_text(pulse.rendered_note + "\n", encoding="utf-8")

    themes_payload = {
        "window_start": pulse.window_start.isoformat(),
        "window_end": pulse.window_end.isoformat(),
        "total_reviews_analyzed": pulse.total_reviews_analyzed,
        "avg_rating": pulse.avg_rating,
        "all_themes": [theme.model_dump(mode="json") for theme in pulse.all_themes],
    }
    (run_dir / "themes.json").write_text(
        json.dumps(themes_payload, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


def save_receipt(receipt: DeliveryReceipt, run_dir: Path) -> Path:
    """Write ``receipt.json`` inside ``run_dir``."""
    run_dir.mkdir(parents=True, exist_ok=True)
    path = run_dir / "receipt.json"
    path.write_text(receipt.model_dump_json(indent=2), encoding="utf-8")
    return path


def load_run_pulse(run_dir: Path) -> VerifiedPulse:
    """Load and validate ``pulse.json`` from an existing run artifact directory."""
    pulse_path = run_dir / "pulse.json"
    if not pulse_path.exists():
        raise FileNotFoundError(f"Missing verified pulse artifact at {pulse_path}")
    return VerifiedPulse.model_validate_json(pulse_path.read_text(encoding="utf-8"))


def load_receipt(run_dir: Path) -> DeliveryReceipt | None:
    """Load ``receipt.json`` if present in ``run_dir``."""
    receipt_path = run_dir / "receipt.json"
    if not receipt_path.exists():
        return None
    return DeliveryReceipt.model_validate_json(receipt_path.read_text(encoding="utf-8"))


def find_delivered_duplicate(
    runs_root: Path,
    pulse: VerifiedPulse,
    current_run_id: str,
) -> str | None:
    """Return an existing delivered ``run_id`` with matching ``(window_start, window_end)``."""
    if not runs_root.exists():
        return None
    for candidate_dir in sorted(runs_root.iterdir()):
        if not candidate_dir.is_dir() or candidate_dir.name == current_run_id:
            continue
        receipt = load_receipt(candidate_dir)
        if receipt is None or receipt.dry_run or receipt.status != "delivered":
            continue
        try:
            prior_pulse = load_run_pulse(candidate_dir)
        except (FileNotFoundError, ValueError):
            continue
        if (
            prior_pulse.window_start == pulse.window_start
            and prior_pulse.window_end == pulse.window_end
        ):
            return candidate_dir.name
    return None


def deliver_pulse(
    pulse: VerifiedPulse,
    *,
    run_id: str,
    artifacts_dir: Path,
    settings: AppSettings,
    docs_port: DocsPort | None = None,
    gmail_port: GmailPort | None = None,
    dry_run: bool = False,
    force: bool = False,
    now_fn: Callable[[], dt.datetime] | None = None,
) -> DeliveryReceipt:
    """Persist run artifacts and execute idempotent Stage 5 Google Docs + Gmail Draft delivery."""
    clock = now_fn or (lambda: dt.datetime.now(dt.UTC))
    runs_root = artifacts_dir / "runs"
    run_dir = runs_root / run_id

    save_pulse_artifacts(pulse, run_dir)

    if dry_run:
        receipt = DeliveryReceipt(
            run_id=run_id,
            executed_at=clock(),
            doc_id=None,
            doc_url=None,
            gmail_draft_id=None,
            dry_run=True,
            status="dry_run",
        )
        save_receipt(receipt, run_dir)
        return receipt

    existing = load_receipt(run_dir)
    if existing is not None and existing.status == "delivered" and not existing.dry_run and not force:
        return existing

    is_partial_retry = (
        existing is not None
        and existing.status == "partial"
        and not existing.dry_run
        and bool(existing.doc_url)
    )
    if not is_partial_retry and not force and not settings.delivery.existing_doc_id:
        duplicate_id = find_delivered_duplicate(runs_root, pulse, run_id)
        if duplicate_id is not None:
            raise DuplicateDeliveryError(
                f"Pulse for {pulse.window_start.isoformat()}..{pulse.window_end.isoformat()} "
                f"was already delivered in run '{duplicate_id}'. Pass --force to deliver again."
            )

    if is_partial_retry and not force and existing is not None:
        doc_id = existing.doc_id
        doc_url = existing.doc_url
    else:
        if docs_port is None:
            raise DeliveryError(
                "DocsPort is required for live delivery.",
                server_name="google_docs",
            )
        doc_title = f"{settings.delivery.doc_title_prefix} — {pulse.window_end.isoformat()}"
        doc_content = render_google_doc_pulse(pulse, product_name=settings.product.name)
        doc_id, doc_url = docs_port.publish_pulse(
            title=doc_title,
            content=doc_content,
            existing_doc_id=settings.delivery.existing_doc_id,
        )
        partial_receipt = DeliveryReceipt(
            run_id=run_id,
            executed_at=clock(),
            doc_id=doc_id,
            doc_url=doc_url,
            gmail_draft_id=None,
            dry_run=False,
            status="partial",
        )
        save_receipt(partial_receipt, run_dir)

    if gmail_port is None:
        raise DeliveryError(
            "GmailPort is required for live delivery.",
            server_name="gmail",
        )
    subject = compose_email_subject(pulse, settings)
    body = compose_email_body(pulse, doc_url or "")
    draft_id = gmail_port.create_draft(
        to=settings.delivery.recipient_alias,
        subject=subject,
        body=body,
    )

    final_receipt = DeliveryReceipt(
        run_id=run_id,
        executed_at=clock(),
        doc_id=doc_id,
        doc_url=doc_url,
        gmail_draft_id=draft_id,
        dry_run=False,
        status="delivered",
    )
    save_receipt(final_receipt, run_dir)
    return final_receipt
