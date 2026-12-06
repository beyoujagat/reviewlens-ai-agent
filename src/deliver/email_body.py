"""Gmail draft subject and body composition for verified weekly pulses."""

from __future__ import annotations

from src.config import AppSettings
from src.models import VerifiedPulse


def compose_email_subject(pulse: VerifiedPulse, settings: AppSettings) -> str:
    """Format the Gmail draft subject line using the configured title prefix and run date."""
    return f"{settings.delivery.doc_title_prefix} ({pulse.window_end.isoformat()})"


def compose_email_body(pulse: VerifiedPulse, doc_url: str) -> str:
    """Compose the Gmail draft body with the Google Doc link and inline <=250-word pulse."""
    return (
        f"Google Doc: {doc_url}\n\n"
        "---\n\n"
        f"{pulse.rendered_note}\n"
    )
