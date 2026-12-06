"""Port protocols and domain exceptions for Google Docs and Gmail draft delivery."""

from __future__ import annotations

from typing import Protocol


class DeliveryError(RuntimeError):
    """Raised when an MCP delivery adapter fails, times out, or lacks auth."""

    def __init__(self, message: str, *, server_name: str | None = None) -> None:
        self.server_name = server_name
        super().__init__(message)


class DuplicateDeliveryError(RuntimeError):
    """Raised when a live run matches an already-delivered (window, date) receipt without --force."""


class DocsPort(Protocol):
    """Abstract port for publishing a weekly pulse document."""

    def publish_pulse(
        self,
        title: str,
        content: str,
        existing_doc_id: str | None = None,
    ) -> tuple[str, str]:
        """Create or update a Google Doc and return ``(doc_id, doc_url)``."""
        ...


class GmailPort(Protocol):
    """Draft-only abstract port for creating a Gmail draft (never sends email)."""

    def create_draft(
        self,
        to: str,
        subject: str,
        body: str,
    ) -> str:
        """Create a Gmail draft and return ``draft_id``."""
        ...
