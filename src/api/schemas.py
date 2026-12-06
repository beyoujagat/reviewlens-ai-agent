"""Pydantic request and response contracts for the ReviewLens FastAPI backend."""

from __future__ import annotations

import datetime as dt
from typing import Any, Literal

from pydantic import BaseModel, Field

from src.models import DeliveryReceipt, DeliveryStatus, ThemeSummary, VerifiedPulse
from src.verify.audit import AuditReport

JobState = Literal["queued", "running", "completed", "failed"]
RunSource = Literal["public", "sample"]


class HealthResponse(BaseModel):
    """Render health check and readiness status without exposing secrets."""

    status: Literal["ok"] = "ok"
    product: str
    model: str
    groq_configured: bool
    mcp_configured: bool
    recipient_configured: bool


class ConfigSummaryResponse(BaseModel):
    """Publicly safe configuration summary for the frontend UI."""

    product_name: str
    play_store_id: str
    app_store_id: str
    window_weeks: int
    max_themes: int
    top_themes: int
    max_words: int
    llm_provider: str
    llm_model: str
    mcp_configured: bool
    recipient_configured: bool


class GenerateRunRequest(BaseModel):
    """Payload to generate (and optionally deliver) a weekly pulse."""

    source: RunSource = "public"
    window_weeks: int = Field(default=12, ge=8, le=12)
    run_date: dt.date | None = None
    play_pages: int = Field(default=2, ge=1, le=10)
    app_pages: int = Field(default=3, ge=1, le=10)
    allow_partial: bool = False
    deliver: bool = False
    force: bool = False


class DeliverRunRequest(BaseModel):
    """Payload for Stage 5 delivery of an existing verified run."""

    force: bool = False


class RunSummaryItem(BaseModel):
    """Compact summary card for listing past runs."""

    run_id: str
    window_start: dt.date
    window_end: dt.date
    total_reviews_analyzed: int
    avg_rating: float
    word_count: int
    status: DeliveryStatus
    dry_run: bool
    executed_at: dt.datetime | None = None
    doc_url: str | None = None
    gmail_draft_id: str | None = None
    top_themes: list[ThemeSummary]


class RunDetailResponse(BaseModel):
    """Full run details including verified pulse, themes, receipt, doc preview, and audit."""

    run_id: str
    pulse: VerifiedPulse
    themes: dict[str, Any]
    receipt: DeliveryReceipt | None = None
    doc_preview: str
    audit: AuditReport


class JobStatusResponse(BaseModel):
    """Asynchronous background job progress for long-running Groq / public fetch runs."""

    job_id: str
    status: JobState
    stage: str
    created_at: dt.datetime
    updated_at: dt.datetime
    run_id: str | None = None
    error: str | None = None
    result: RunDetailResponse | None = None
