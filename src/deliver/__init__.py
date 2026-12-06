"""MCP delivery adapters, artifact persistence, and email draft composition."""

from src.deliver.artifacts import (
    deliver_pulse,
    find_delivered_duplicate,
    generate_run_id,
    load_receipt,
    load_run_pulse,
    save_pulse_artifacts,
    save_receipt,
)
from src.deliver.email_body import compose_email_body, compose_email_subject
from src.deliver.mcp_client import McpDocsAdapter, McpGmailAdapter
from src.deliver.ports import DeliveryError, DocsPort, DuplicateDeliveryError, GmailPort

__all__ = [
    "DeliveryError",
    "DocsPort",
    "DuplicateDeliveryError",
    "GmailPort",
    "McpDocsAdapter",
    "McpGmailAdapter",
    "compose_email_body",
    "compose_email_subject",
    "deliver_pulse",
    "find_delivered_duplicate",
    "generate_run_id",
    "load_receipt",
    "load_run_pulse",
    "save_pulse_artifacts",
    "save_receipt",
]
