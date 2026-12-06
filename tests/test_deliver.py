"""Tests for Phase 5 MCP delivery adapters, artifact idempotency, and CLI orchestrator."""

from __future__ import annotations

import datetime as dt
import io
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from src.analyze import MockLLMClient
from src.cli import main, run_cli
from src.config import AppSettings, DeliverySettings, load_mcp_config
from src.deliver import (
    DeliveryError,
    DuplicateDeliveryError,
    McpDocsAdapter,
    McpGmailAdapter,
    compose_email_body,
    compose_email_subject,
    deliver_pulse,
    generate_run_id,
    load_receipt,
    load_run_pulse,
)
from src.deliver.mcp_client import resolve_env_placeholders
from src.models import ActionIdea, QuoteCandidate, ThemeSummary, VerifiedPulse
from src.verify import count_words, render_pulse_markdown
from tests.test_pipeline_dry_run import _build_happy_handler

REPO_ROOT = Path(__file__).resolve().parent.parent
FIXTURES_DIR = REPO_ROOT / "tests" / "fixtures"


def _settings(*, existing_doc_id: str | None = None) -> AppSettings:
    return AppSettings(
        delivery=DeliverySettings(
            doc_title_prefix="Groww Weekly Review Pulse",
            existing_doc_id=existing_doc_id,
            recipient_alias="pulse-team@example.com",
        )
    )


def _sample_verified_pulse() -> VerifiedPulse:
    themes = [
        ThemeSummary(
            theme_id="payments_upi",
            label="Payments & UPI",
            review_count=15,
            share_pct=34.0,
            avg_rating=2.1,
            summary="UPI mandate failures and wallet sync delays persist.",
        ),
        ThemeSummary(
            theme_id="onboarding_kyc",
            label="Onboarding & KYC",
            review_count=12,
            share_pct=27.0,
            avg_rating=2.3,
            summary="Video KYC stalls and repeated re-KYC prompts frustrates users.",
        ),
        ThemeSummary(
            theme_id="order_execution",
            label="Order Execution & Charts",
            review_count=10,
            share_pct=23.0,
            avg_rating=2.5,
            summary="Candlestick charts freeze around 9:15 AM market open.",
        ),
    ]
    quotes = [
        QuoteCandidate(
            review_id="rev_1",
            store="play_store",
            rating=1,
            verbatim_text="UPI mandate for my monthly SIP failed twice while money was debited.",
        ),
        QuoteCandidate(
            review_id="rev_2",
            store="app_store",
            rating=2,
            verbatim_text="Keeps asking for PAN and Aadhaar eSign again after completing onboarding.",
        ),
        QuoteCandidate(
            review_id="rev_3",
            store="play_store",
            rating=1,
            verbatim_text="Live candlestick charts froze at 9:15 AM and my limit order failed.",
        ),
    ]
    actions = [
        ActionIdea(
            theme_id="payments_upi",
            audience="Product/Growth",
            action="Add real-time NPCI mandate polling with automated retry guidance.",
        ),
        ActionIdea(
            theme_id="onboarding_kyc",
            audience="Support",
            action="Expose video KYC review SLA and exact rejection codes in app.",
        ),
        ActionIdea(
            theme_id="order_execution",
            audience="Leadership",
            action="Scale 9:15 AM market-open chart streaming capacity ahead of expiry.",
        ),
    ]
    base = VerifiedPulse(
        window_start=dt.date(2026, 9, 12),
        window_end=dt.date(2026, 12, 5),
        total_reviews_analyzed=44,
        avg_rating=2.3,
        all_themes=themes,
        top_themes=themes,
        quotes=quotes,
        action_ideas=actions,
        rendered_note="placeholder",
        word_count=1,
    )
    rendered = render_pulse_markdown(base)
    return base.model_copy(update={"rendered_note": rendered, "word_count": count_words(rendered)})


class _FakeDocsPort:
    def __init__(self, *, fail: bool = False) -> None:
        self.calls: list[dict[str, Any]] = []
        self.fail = fail

    def publish_pulse(
        self,
        title: str,
        content: str,
        existing_doc_id: str | None = None,
    ) -> tuple[str, str]:
        self.calls.append({"title": title, "content": content, "existing_doc_id": existing_doc_id})
        if self.fail:
            raise DeliveryError("[google_docs] Simulated failure", server_name="google_docs")
        doc_id = existing_doc_id or "doc_abc123"
        return doc_id, f"https://docs.google.com/document/d/{doc_id}/edit"


class _FakeGmailPort:
    def __init__(self, *, fail: bool = False) -> None:
        self.calls: list[dict[str, Any]] = []
        self.fail = fail

    def create_draft(self, to: str, subject: str, body: str) -> str:
        self.calls.append({"to": to, "subject": subject, "body": body})
        if self.fail:
            raise DeliveryError("[gmail] Simulated timeout", server_name="gmail")
        return "draft_xyz789"


def test_dry_run_writes_artifacts_and_never_calls_mcp_ports(tmp_path: Path) -> None:
    pulse = _sample_verified_pulse()
    run_id = generate_run_id(pulse)
    docs = _FakeDocsPort()
    gmail = _FakeGmailPort()

    receipt = deliver_pulse(
        pulse,
        run_id=run_id,
        artifacts_dir=tmp_path,
        settings=_settings(),
        docs_port=docs,
        gmail_port=gmail,
        dry_run=True,
    )

    assert receipt.dry_run is True
    assert receipt.status == "dry_run"
    assert docs.calls == []
    assert gmail.calls == []

    run_dir = tmp_path / "runs" / run_id
    assert (run_dir / "pulse.json").exists()
    assert (run_dir / "pulse.md").exists()
    assert (run_dir / "themes.json").exists()
    assert (run_dir / "receipt.json").exists()
    assert load_run_pulse(run_dir) == pulse


def test_partial_delivery_recovery_skips_docs_on_retry(tmp_path: Path) -> None:
    pulse = _sample_verified_pulse()
    run_id = generate_run_id(pulse)
    docs = _FakeDocsPort()
    failing_gmail = _FakeGmailPort(fail=True)

    with pytest.raises(DeliveryError, match="gmail"):
        deliver_pulse(
            pulse,
            run_id=run_id,
            artifacts_dir=tmp_path,
            settings=_settings(),
            docs_port=docs,
            gmail_port=failing_gmail,
            dry_run=False,
        )

    run_dir = tmp_path / "runs" / run_id
    partial_receipt = load_receipt(run_dir)
    assert partial_receipt is not None
    assert partial_receipt.status == "partial"
    assert partial_receipt.doc_id == "doc_abc123"
    assert partial_receipt.doc_url == "https://docs.google.com/document/d/doc_abc123/edit"
    assert partial_receipt.gmail_draft_id is None
    assert len(docs.calls) == 1

    # Retry via --deliver-only skips DocsPort and calls only GmailPort
    healthy_gmail = _FakeGmailPort()
    docs_retry = _FakeDocsPort()
    final_receipt = deliver_pulse(
        load_run_pulse(run_dir),
        run_id=run_id,
        artifacts_dir=tmp_path,
        settings=_settings(),
        docs_port=docs_retry,
        gmail_port=healthy_gmail,
        dry_run=False,
    )

    assert final_receipt.status == "delivered"
    assert final_receipt.doc_id == "doc_abc123"
    assert final_receipt.gmail_draft_id == "draft_xyz789"
    assert docs_retry.calls == []
    assert len(healthy_gmail.calls) == 1
    assert "https://docs.google.com/document/d/doc_abc123/edit" in healthy_gmail.calls[0]["body"]
    assert pulse.rendered_note in healthy_gmail.calls[0]["body"]


def test_duplicate_live_delivery_blocked_unless_forced_or_existing_doc(tmp_path: Path) -> None:
    pulse = _sample_verified_pulse()
    first_id = generate_run_id(pulse)
    docs = _FakeDocsPort()
    gmail = _FakeGmailPort()

    deliver_pulse(
        pulse,
        run_id=first_id,
        artifacts_dir=tmp_path,
        settings=_settings(),
        docs_port=docs,
        gmail_port=gmail,
    )

    second_id = f"{first_id}_dup"
    with pytest.raises(DuplicateDeliveryError, match="--force"):
        deliver_pulse(
            pulse,
            run_id=second_id,
            artifacts_dir=tmp_path,
            settings=_settings(),
            docs_port=docs,
            gmail_port=gmail,
        )

    # Allowed when force=True
    forced_receipt = deliver_pulse(
        pulse,
        run_id=second_id,
        artifacts_dir=tmp_path,
        settings=_settings(),
        docs_port=docs,
        gmail_port=gmail,
        force=True,
    )
    assert forced_receipt.status == "delivered"


def test_mcp_adapters_parse_json_and_text_urls_and_block_send_tools() -> None:
    mcp_cfg = load_mcp_config(REPO_ROOT / "config" / "mcp_servers.example.json")
    seen_calls: list[tuple[str, dict[str, Any]]] = []

    @dataclass
    class _FakeContent:
        text: str

    @dataclass
    class _FakeToolResult:
        content: list[_FakeContent]
        isError: bool = False

    def docs_caller(tool_name: str, args: dict[str, Any]) -> Any:
        seen_calls.append((tool_name, args))
        if tool_name == "create_document":
            return _FakeToolResult(
                content=[
                    _FakeContent(
                        text="Created document at https://docs.google.com/document/d/1AbC_xYz99/edit?usp=sharing"
                    )
                ]
            )
        return {"documentId": args["documentId"], "url": f"https://docs.google.com/document/d/{args['documentId']}/edit"}

    docs_adapter = McpDocsAdapter(mcp_cfg.google_docs, tool_caller=docs_caller)
    doc_id, doc_url = docs_adapter.publish_pulse("Title", "Body")
    assert doc_id == "1AbC_xYz99"
    assert "1AbC_xYz99" in doc_url
    assert seen_calls[0] == ("create_document", {"title": "Title", "content": "Body"})

    doc_id_upd, _ = docs_adapter.publish_pulse("Title", "Updated", existing_doc_id="existing_1")
    assert doc_id_upd == "existing_1"
    assert seen_calls[1] == ("update_document", {"documentId": "existing_1", "content": "Updated"})

    # Gmail adapter draft creation + isError surface naming server
    gmail_adapter = McpGmailAdapter(
        mcp_cfg.gmail,
        tool_caller=lambda name, args: json.dumps({"id": "draft_999", "tool": name, "to": args["to"]}),
    )
    assert not hasattr(gmail_adapter, "send_email")
    assert gmail_adapter.create_draft("me@example.com", "Subj", "Body") == "draft_999"

    bad_gmail_cfg = mcp_cfg.gmail.model_copy(
        update={
            "tools": mcp_cfg.gmail.tools.model_copy(
                update={"create_draft": mcp_cfg.gmail.tools.create_draft.model_copy(update={"name": "send_email"})}
            )
        }
    )
    with pytest.raises(DeliveryError, match="Refusing send-capable tool"):
        McpGmailAdapter(bad_gmail_cfg)

    err_docs = McpDocsAdapter(
        mcp_cfg.google_docs,
        tool_caller=lambda _n, _a: _FakeToolResult(content=[_FakeContent(text="OAuth expired")], isError=True),
    )
    with pytest.raises(DeliveryError, match="google_docs"):
        err_docs.publish_pulse("T", "B")


def test_email_composer_includes_doc_url_and_note() -> None:
    pulse = _sample_verified_pulse()
    settings = _settings()
    subject = compose_email_subject(pulse, settings)
    body = compose_email_body(pulse, "https://docs.google.com/document/d/doc_1/edit")
    assert subject == "Groww Weekly Review Pulse (2026-12-05)"
    assert "Google Doc: https://docs.google.com/document/d/doc_1/edit" in body
    assert pulse.rendered_note in body


def test_cli_dry_run_and_deliver_only_end_to_end(tmp_path: Path) -> None:
    llm = MockLLMClient(handler=_build_happy_handler())
    stdout_dry = io.StringIO()

    dry_receipt = run_cli(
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
        stdout=stdout_dry,
    )

    assert dry_receipt.status == "dry_run"
    assert dry_receipt.dry_run is True
    assert "Verification: PASSED" in stdout_dry.getvalue()
    assert "# Groww Weekly Review Pulse (2026-09-12 to 2026-12-05)" in stdout_dry.getvalue()

    # Now deliver the persisted run via --deliver-only without calling any LLM
    docs = _FakeDocsPort()
    gmail = _FakeGmailPort()
    stdout_live = io.StringIO()
    live_receipt = run_cli(
        [
            "--deliver-only",
            dry_receipt.run_id,
            "--artifacts-dir",
            str(tmp_path),
        ],
        docs_port=docs,
        gmail_port=gmail,
        stdout=stdout_live,
    )

    assert live_receipt.status == "delivered"
    assert live_receipt.doc_id == "doc_abc123"
    assert live_receipt.gmail_draft_id == "draft_xyz789"
    assert len(docs.calls) == 1
    assert len(gmail.calls) == 1

    # Invalid window-weeks rejected cleanly by main()
    assert main(["--from-export", str(FIXTURES_DIR / "sample_reviews.json"), "--window-weeks", "15"]) == 1


def test_two_step_create_then_update_doc_and_env_header_expansion() -> None:
    mcp_cfg = load_mcp_config(REPO_ROOT / "config" / "mcp_servers.example.json")
    two_step_docs_cfg = mcp_cfg.google_docs.model_copy(
        update={
            "transport": "streamable_http",
            "url": "https://example.vercel.app/mcp",
            "headers": {"Authorization": "Bearer ${MCP_AUTH_TOKEN}"},
            "tools": mcp_cfg.google_docs.tools.model_copy(
                update={
                    "create_doc": mcp_cfg.google_docs.tools.create_doc.model_copy(
                        update={"name": "reviewlens_document_create", "content_arg": None}
                    ),
                    "update_doc": mcp_cfg.google_docs.tools.update_doc.model_copy(
                        update={"name": "reviewlens_document_update"}
                    ),
                }
            ),
            "response_fields": {"doc_id": "documentId", "doc_url": "documentUrl"},
        }
    )
    calls: list[tuple[str, dict[str, Any]]] = []

    def caller(tool_name: str, args: dict[str, Any]) -> Any:
        calls.append((tool_name, args))
        if tool_name == "reviewlens_document_create":
            return {
                "documentId": "doc_2step",
                "documentUrl": "https://docs.google.com/document/d/doc_2step/edit",
            }
        return {"ok": True}

    adapter = McpDocsAdapter(two_step_docs_cfg, tool_caller=caller)
    doc_id, doc_url = adapter.publish_pulse("Pulse Title", "Pulse Body")
    assert doc_id == "doc_2step"
    assert doc_url == "https://docs.google.com/document/d/doc_2step/edit"
    assert calls == [
        ("reviewlens_document_create", {"title": "Pulse Title"}),
        ("reviewlens_document_update", {"documentId": "doc_2step", "content": "Pulse Body"}),
    ]

    assert resolve_env_placeholders(
        two_step_docs_cfg.headers,
        "google_docs",
        environ={"MCP_AUTH_TOKEN": "tok-123"},
    ) == {"Authorization": "Bearer tok-123"}

    with pytest.raises(DeliveryError, match="MCP_AUTH_TOKEN"):
        resolve_env_placeholders(two_step_docs_cfg.headers, "google_docs", environ={})

    # Application-level {"success": false, "error": ...} surfaces cleanly as DeliveryError
    err_json_docs = McpDocsAdapter(
        two_step_docs_cfg,
        tool_caller=lambda _n, _a: {
            "success": False,
            "error": "REMOTE_STATE_UNCERTAIN",
            "message": "Operation did not complete.",
        },
    )
    with pytest.raises(DeliveryError, match="REMOTE_STATE_UNCERTAIN"):
        err_json_docs.publish_pulse("T", "B")
