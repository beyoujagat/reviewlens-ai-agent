"""Tests for Phase 0 Pydantic domain models and invariants."""

from __future__ import annotations

import datetime as dt

import pytest
from pydantic import ValidationError

from src.models import (
    ActionIdea,
    DeliveryReceipt,
    DraftPulse,
    QuoteCandidate,
    SanitizedReview,
    ThemeSummary,
    VerificationError,
    VerificationResult,
    VerifiedPulse,
)


def _sample_theme(idx: int) -> ThemeSummary:
    return ThemeSummary(
        theme_id=f"theme_{idx}",
        label=f"Theme {idx}",
        review_count=10,
        share_pct=20.0,
        avg_rating=2.5,
        summary="Users hit intermittent delays.",
    )


def _sample_quote(idx: int) -> QuoteCandidate:
    return QuoteCandidate(
        review_id=f"rev_{idx}",
        store="play_store",
        rating=2,
        verbatim_text="UPI payment got stuck during checkout.",
    )


def _sample_action(idx: int) -> ActionIdea:
    return ActionIdea(
        theme_id=f"theme_{idx}",
        audience="Product/Growth",
        action="Add retry banner on pending UPI mandates.",
    )


def test_sanitized_review_forbids_identity_fields() -> None:
    review = SanitizedReview(
        review_id="abc123def4567890",
        store="play_store",
        rating=4,
        title="Good app",
        text="SIP setup was quick and smooth.",
        date=dt.date(2026, 11, 20),
    )
    assert review.rating == 4

    with pytest.raises(ValidationError):
        SanitizedReview(
            review_id="abc123def4567890",
            store="play_store",
            rating=4,
            text="SIP setup was quick.",
            date=dt.date(2026, 11, 20),
            userName="Rahul Sharma",  # type: ignore[call-arg]
        )


def test_draft_pulse_rejects_inverted_window() -> None:
    with pytest.raises(ValidationError):
        DraftPulse(
            window_start=dt.date(2026, 12, 1),
            window_end=dt.date(2026, 11, 1),
            total_reviews_analyzed=50,
            avg_rating=3.2,
            all_themes=[_sample_theme(1)],
            top_themes=[_sample_theme(1)],
            quotes=[_sample_quote(1), _sample_quote(2), _sample_quote(3)],
            action_ideas=[_sample_action(1), _sample_action(2), _sample_action(3)],
        )


def test_verified_pulse_enforces_hard_bounds() -> None:
    valid = VerifiedPulse(
        window_start=dt.date(2026, 9, 12),
        window_end=dt.date(2026, 12, 5),
        total_reviews_analyzed=50,
        avg_rating=3.1,
        all_themes=[_sample_theme(i) for i in range(1, 6)],
        top_themes=[_sample_theme(i) for i in range(1, 4)],
        quotes=[_sample_quote(1), _sample_quote(2), _sample_quote(3)],
        action_ideas=[_sample_action(1), _sample_action(2), _sample_action(3)],
        rendered_note="Groww Weekly Pulse summary within budget.",
        word_count=6,
    )
    assert valid.word_count == 6

    with pytest.raises(ValidationError):
        VerifiedPulse(
            window_start=dt.date(2026, 9, 12),
            window_end=dt.date(2026, 12, 5),
            total_reviews_analyzed=50,
            avg_rating=3.1,
            all_themes=[_sample_theme(i) for i in range(1, 7)],  # 6 themes (>5)
            top_themes=[_sample_theme(i) for i in range(1, 4)],
            quotes=[_sample_quote(1), _sample_quote(2), _sample_quote(3)],
            action_ideas=[_sample_action(1), _sample_action(2), _sample_action(3)],
            rendered_note="Note",
            word_count=1,
        )

    with pytest.raises(ValidationError):
        VerifiedPulse(
            window_start=dt.date(2026, 9, 12),
            window_end=dt.date(2026, 12, 5),
            total_reviews_analyzed=50,
            avg_rating=3.1,
            all_themes=[_sample_theme(1)],
            top_themes=[_sample_theme(1)],
            quotes=[_sample_quote(1), _sample_quote(2), _sample_quote(3)],
            action_ideas=[_sample_action(1), _sample_action(2), _sample_action(3)],
            rendered_note="Too long",
            word_count=251,
        )


def test_verification_result_and_receipt() -> None:
    res = VerificationResult(
        passed=False,
        errors=[
            VerificationError(
                code="NON_VERBATIM_QUOTE",
                detail="Quote not found in sanitized review text.",
                offending_ids=["rev_1"],
            )
        ],
    )
    assert not res.passed

    receipt = DeliveryReceipt(
        run_id="2026-12-05_a1b2c3",
        executed_at=dt.datetime(2026, 12, 5, 19, 0, 0),
        dry_run=True,
        status="dry_run",
    )
    assert receipt.doc_id is None
