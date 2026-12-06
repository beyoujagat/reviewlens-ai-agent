"""Shared Pydantic domain contracts for the ReviewLens AI Agent pipeline."""

from __future__ import annotations

import datetime as dt
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

StoreType = Literal["play_store", "app_store"]
AudienceType = Literal["Product/Growth", "Support", "Leadership"]
VerificationErrorCode = Literal[
    "TOO_MANY_THEMES",
    "NON_VERBATIM_QUOTE",
    "PII_DETECTED",
    "WORD_LIMIT_EXCEEDED",
    "INVALID_COUNTS",
]
DeliveryStatus = Literal["dry_run", "partial", "delivered"]


class SanitizedReview(BaseModel):
    """Canonical review record with zero reviewer identity attributes."""

    model_config = ConfigDict(extra="forbid")

    review_id: str = Field(min_length=1)
    store: StoreType
    rating: Literal[1, 2, 3, 4, 5]
    title: str = ""
    text: str
    date: dt.date


class ThemeDefinition(BaseModel):
    """Single theme returned by Pass 1 taxonomy discovery."""

    theme_id: str = Field(min_length=1)
    label: str = Field(min_length=1)
    description: str = Field(min_length=1)


class ReviewClassification(BaseModel):
    """Pass 2 mapping of one review to one primary theme."""

    review_id: str = Field(min_length=1)
    theme_id: str = Field(min_length=1)


class ThemeSummary(BaseModel):
    """Aggregated theme statistics and optional 1-sentence synthesis."""

    theme_id: str = Field(min_length=1)
    label: str = Field(min_length=1)
    review_count: int = Field(ge=0)
    share_pct: float = Field(ge=0.0, le=100.0)
    avg_rating: float = Field(ge=1.0, le=5.0)
    summary: str = ""
    sample_review_ids: list[str] = Field(default_factory=list)


class QuoteCandidate(BaseModel):
    """Verbatim user quote tied back to its source review."""

    review_id: str = Field(min_length=1)
    store: StoreType
    rating: Literal[1, 2, 3, 4, 5]
    verbatim_text: str = Field(min_length=1)


class ActionIdea(BaseModel):
    """Concrete next step grounded in an identified theme."""

    theme_id: str = Field(min_length=1)
    audience: AudienceType
    action: str = Field(min_length=1)


class DraftPulse(BaseModel):
    """Unverified weekly pulse produced by Stage 3 synthesis."""

    window_start: dt.date
    window_end: dt.date
    total_reviews_analyzed: int = Field(ge=0)
    avg_rating: float = Field(ge=1.0, le=5.0)
    all_themes: list[ThemeSummary]
    top_themes: list[ThemeSummary]
    quotes: list[QuoteCandidate]
    action_ideas: list[ActionIdea]

    @model_validator(mode="after")
    def _validate_window(self) -> DraftPulse:
        if self.window_start > self.window_end:
            raise ValueError("window_start must not be after window_end")
        return self


class VerifiedPulse(DraftPulse):
    """Pulse guaranteed to satisfy all deterministic verification gates."""

    all_themes: list[ThemeSummary] = Field(min_length=1, max_length=5)
    top_themes: list[ThemeSummary] = Field(min_length=1, max_length=3)
    quotes: list[QuoteCandidate] = Field(min_length=3, max_length=3)
    action_ideas: list[ActionIdea] = Field(min_length=3, max_length=3)
    rendered_note: str = Field(min_length=1)
    word_count: int = Field(ge=1, le=250)


class VerificationError(BaseModel):
    """Structured failure emitted by Stage 4 constraint checks."""

    code: VerificationErrorCode
    detail: str = Field(min_length=1)
    offending_ids: list[str] = Field(default_factory=list)


class VerificationResult(BaseModel):
    """Outcome of running all deterministic verification gates."""

    passed: bool
    errors: list[VerificationError] = Field(default_factory=list)


class DeliveryReceipt(BaseModel):
    """Audit receipt persisted under artifacts/runs/<run_id>/receipt.json."""

    run_id: str = Field(min_length=1)
    executed_at: dt.datetime
    doc_id: str | None = None
    doc_url: str | None = None
    gmail_draft_id: str | None = None
    dry_run: bool
    status: DeliveryStatus
