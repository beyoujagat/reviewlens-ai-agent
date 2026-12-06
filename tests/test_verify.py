"""Tests for Phase 3 canonical note renderer and deterministic constraint verifier."""

from __future__ import annotations

import datetime as dt

from src.config import AppSettings, DeliverySettings
from src.models import (
    ActionIdea,
    DraftPulse,
    QuoteCandidate,
    SanitizedReview,
    ThemeSummary,
)
from src.verify import count_words, render_google_doc_pulse, render_pulse_markdown, verify_pulse


def _settings() -> AppSettings:
    return AppSettings(delivery=DeliverySettings(recipient_alias="me@example.com"))


def _sample_reviews() -> dict[str, SanitizedReview]:
    reviews = [
        SanitizedReview(
            review_id="rev_upi_1",
            store="play_store",
            rating=1,
            title="UPI autopay failed",
            text="UPI mandate for my ₹1,500 monthly SIP failed twice while money was debited.",
            date=dt.date(2026, 12, 4),
        ),
        SanitizedReview(
            review_id="rev_kyc_1",
            store="app_store",
            rating=2,
            title="Re-KYC loop",
            text="Keeps asking for PAN and Aadhaar eSign again after completing onboarding.",
            date=dt.date(2026, 12, 1),
        ),
        SanitizedReview(
            review_id="rev_ord_1",
            store="play_store",
            rating=1,
            title="Chart freeze at open",
            text="Live candlestick charts froze at 9:15 AM and my limit order failed to execute.",
            date=dt.date(2026, 12, 3),
        ),
        SanitizedReview(
            review_id="rev_typo_1",
            store="app_store",
            rating=2,
            title="Login bug",
            text="App won't open after the latest update on iOS and keeps showing retry.",
            date=dt.date(2026, 12, 2),
        ),
    ]
    return {r.review_id: r for r in reviews}


def _sample_themes(count: int = 5) -> list[ThemeSummary]:
    data = [
        ("upi_payments", "Payments & UPI", 14, 32.0, 2.1, "Mandate failures and delayed wallet updates."),
        ("onboarding_kyc", "Onboarding & KYC", 11, 25.0, 2.3, "Video KYC stalls and repeated re-KYC prompts."),
        ("order_charts", "Order Execution & Charts", 9, 20.0, 2.6, "Chart freezes at 9:15 AM market open."),
        ("withdrawals", "Withdrawals & Settlements", 6, 14.0, 2.4, "T+1 settlement confusion and bank payout delays."),
        ("statements_ux", "Statements & App UX", 4, 9.0, 3.0, "Tax PDF crashes and biometric login loops."),
    ]
    return [
        ThemeSummary(
            theme_id=tid,
            label=label,
            review_count=cnt,
            share_pct=share,
            avg_rating=avg,
            summary=summary,
        )
        for tid, label, cnt, share, avg, summary in data[:count]
    ]


def _valid_draft() -> DraftPulse:
    all_themes = _sample_themes(5)
    return DraftPulse(
        window_start=dt.date(2026, 9, 12),
        window_end=dt.date(2026, 12, 5),
        total_reviews_analyzed=44,
        avg_rating=2.4,
        all_themes=all_themes,
        top_themes=all_themes[:3],
        quotes=[
            QuoteCandidate(
                review_id="rev_upi_1",
                store="play_store",
                rating=1,
                verbatim_text="UPI mandate for my ₹1,500 monthly SIP failed twice while money was debited.",
            ),
            QuoteCandidate(
                review_id="rev_kyc_1",
                store="app_store",
                rating=2,
                verbatim_text="Keeps asking for PAN and Aadhaar eSign again after completing onboarding.",
            ),
            QuoteCandidate(
                review_id="rev_ord_1",
                store="play_store",
                rating=1,
                verbatim_text="Live candlestick charts froze at 9:15 AM and my limit order failed to execute.",
            ),
        ],
        action_ideas=[
            ActionIdea(
                theme_id="upi_payments",
                audience="Product/Growth",
                action="Add real-time NPCI mandate status polling with auto-retry prompts.",
            ),
            ActionIdea(
                theme_id="onboarding_kyc",
                audience="Support",
                action="Publish video KYC progress tracker and clear rejection reason codes.",
            ),
            ActionIdea(
                theme_id="order_charts",
                audience="Leadership",
                action="Prioritize 9:15 AM chart websocket load testing before next expiry.",
            ),
        ],
    )


def test_valid_draft_passes_and_renders_canonical_markdown() -> None:
    draft = _valid_draft()
    verified, result = verify_pulse(draft, _sample_reviews(), _settings())

    assert result.passed is True
    assert result.errors == []
    assert verified is not None
    assert verified.word_count == count_words(verified.rendered_note)
    assert verified.word_count <= 250
    assert "# Groww Weekly Review Pulse (2026-09-12 to 2026-12-05)" in verified.rendered_note
    assert "## Top 3 Themes" in verified.rendered_note
    assert "## User Voices" in verified.rendered_note
    assert "## Next Actions" in verified.rendered_note
    assert "Play Store, 1★" in verified.rendered_note
    assert "App Store, 2★" in verified.rendered_note


def test_typographic_quotes_and_whitespace_normalization_passes() -> None:
    draft = _valid_draft()
    draft.quotes[2] = QuoteCandidate(
        review_id="rev_typo_1",
        store="app_store",
        rating=2,
        verbatim_text="App won’t   open\nafter the latest update on iOS",
    )
    verified, result = verify_pulse(draft, _sample_reviews(), _settings())
    assert result.passed is True
    assert verified is not None


def test_paraphrased_and_ellipsis_stitched_quotes_rejected() -> None:
    draft = _valid_draft()
    draft.quotes[0] = QuoteCandidate(
        review_id="rev_upi_1",
        store="play_store",
        rating=1,
        # Altered one word: "twice" -> "thrice"
        verbatim_text="UPI mandate for my ₹1,500 monthly SIP failed thrice while money was debited.",
    )
    verified, result = verify_pulse(draft, _sample_reviews(), _settings())
    assert verified is None
    assert not result.passed
    assert [e.code for e in result.errors] == ["NON_VERBATIM_QUOTE"]
    assert result.errors[0].offending_ids == ["rev_upi_1"]

    # Ellipsis-stitched non-contiguous snippet (VER-01)
    draft2 = _valid_draft()
    draft2.quotes[2] = QuoteCandidate(
        review_id="rev_ord_1",
        store="play_store",
        rating=1,
        verbatim_text="Live candlestick charts froze... failed to execute.",
    )
    verified2, result2 = verify_pulse(draft2, _sample_reviews(), _settings())
    assert verified2 is None
    assert [e.code for e in result2.errors] == ["NON_VERBATIM_QUOTE"]


def test_missing_duplicate_short_and_mismatched_quotes_rejected() -> None:
    # Missing review_id
    draft_missing = _valid_draft()
    draft_missing.quotes[1].review_id = "rev_does_not_exist"
    _, res_missing = verify_pulse(draft_missing, _sample_reviews(), _settings())
    assert [e.code for e in res_missing.errors] == ["NON_VERBATIM_QUOTE"]
    assert res_missing.errors[0].offending_ids == ["rev_does_not_exist"]

    # Duplicate review_id across quotes (VER-03)
    draft_dup = _valid_draft()
    draft_dup.quotes[1] = QuoteCandidate(
        review_id="rev_upi_1",
        store="play_store",
        rating=1,
        verbatim_text="UPI mandate for my ₹1,500 monthly SIP failed twice",
    )
    _, res_dup = verify_pulse(draft_dup, _sample_reviews(), _settings())
    assert [e.code for e in res_dup.errors] == ["NON_VERBATIM_QUOTE"]
    assert res_dup.errors[0].offending_ids == ["rev_upi_1"]

    # Trivial <4-word quote (VER-02)
    draft_short = _valid_draft()
    draft_short.quotes[0].verbatim_text = "UPI mandate failed"
    _, res_short = verify_pulse(draft_short, _sample_reviews(), _settings())
    assert [e.code for e in res_short.errors] == ["NON_VERBATIM_QUOTE"]

    # Store/rating mismatch
    draft_mismatch = _valid_draft()
    draft_mismatch.quotes[0].store = "app_store"
    _, res_mismatch = verify_pulse(draft_mismatch, _sample_reviews(), _settings())
    assert [e.code for e in res_mismatch.errors] == ["NON_VERBATIM_QUOTE"]


def test_too_many_themes_and_cardinality_checks() -> None:
    # 6 themes in all_themes -> TOO_MANY_THEMES
    draft_six = _valid_draft()
    draft_six.all_themes.append(
        ThemeSummary(
            theme_id="extra_theme",
            label="Extra Theme",
            review_count=2,
            share_pct=4.0,
            avg_rating=3.0,
            summary="Extra bucket exceeding max 5 themes.",
        )
    )
    verified, result = verify_pulse(draft_six, _sample_reviews(), _settings())
    assert verified is None
    assert [e.code for e in result.errors] == ["TOO_MANY_THEMES"]
    assert result.errors[0].offending_ids == ["extra_theme"]

    # Fewer than 3 natural themes (ANA-01): 2 themes total & 2 top_themes passes
    draft_two = _valid_draft()
    draft_two.all_themes = draft_two.all_themes[:2]
    draft_two.top_themes = draft_two.all_themes[:2]
    draft_two.action_ideas[2].theme_id = "upi_payments"
    verified_two, res_two = verify_pulse(draft_two, _sample_reviews(), _settings())
    assert res_two.passed is True
    assert verified_two is not None
    assert "## Top 2 Themes" in verified_two.rendered_note

    # Invalid counts: only 2 quotes + action referencing unknown theme_id
    draft_bad_counts = _valid_draft()
    draft_bad_counts.quotes = draft_bad_counts.quotes[:2]
    draft_bad_counts.action_ideas[0].theme_id = "nonexistent_theme"
    _, res_bad_counts = verify_pulse(draft_bad_counts, _sample_reviews(), _settings())
    assert not res_bad_counts.passed
    assert all(e.code == "INVALID_COUNTS" for e in res_bad_counts.errors)
    assert len(res_bad_counts.errors) == 2


def test_word_limit_exact_250_passes_and_251_fails() -> None:
    draft = _valid_draft()
    base_words = count_words(render_pulse_markdown(draft))
    needed_for_250 = 250 - base_words
    assert needed_for_250 > 0

    # Pad action[0] to land on exactly 250 whitespace tokens
    filler_250 = " ".join(["word"] * needed_for_250)
    draft.action_ideas[0].action = f"{draft.action_ideas[0].action} {filler_250}"
    verified_250, res_250 = verify_pulse(draft, _sample_reviews(), _settings())
    assert res_250.passed is True
    assert verified_250 is not None
    assert verified_250.word_count == 250

    # Add 1 more word -> 251 words -> WORD_LIMIT_EXCEEDED with delta 1
    draft.action_ideas[0].action = f"{draft.action_ideas[0].action} extra"
    verified_251, res_251 = verify_pulse(draft, _sample_reviews(), _settings())
    assert verified_251 is None
    assert [e.code for e in res_251.errors] == ["WORD_LIMIT_EXCEEDED"]
    assert "251 words" in res_251.errors[0].detail
    assert "by 1 words" in res_251.errors[0].detail


def test_leaked_pii_triggers_pii_detected() -> None:
    draft = _valid_draft()
    draft.action_ideas[1].action = "Escalate stuck KYC tickets to +91 9876543210 immediately."
    verified, result = verify_pulse(draft, _sample_reviews(), _settings())

    assert verified is None
    assert [e.code for e in result.errors] == ["PII_DETECTED"]
    assert "PHONE" in result.errors[0].detail


def test_verifier_collects_multiple_errors_in_single_pass() -> None:
    draft = _valid_draft()
    draft.quotes[0].verbatim_text = "Completely invented quote that does not exist anywhere."
    filler = " ".join(["extra"] * 200)
    draft.action_ideas[0].action = f"{draft.action_ideas[0].action} {filler}"

    verified, result = verify_pulse(draft, _sample_reviews(), _settings())
    assert verified is None
    codes = {e.code for e in result.errors}
    assert codes == {"NON_VERBATIM_QUOTE", "WORD_LIMIT_EXCEEDED"}


def test_render_google_doc_pulse_produces_structured_tables_and_bars() -> None:
    verified, result = verify_pulse(_valid_draft(), _sample_reviews(), _settings())
    assert result.passed is True
    assert verified is not None

    doc_text = render_google_doc_pulse(verified, product_name="Groww")
    assert "GROWW WEEKLY REVIEW PULSE" in doc_text
    assert "TOP 3 THEMES & VOLUME CHART" in doc_text
    assert "Volume Graph" in doc_text
    assert "█" in doc_text
    assert "NEXT ACTIONS" in doc_text
    assert "**" not in doc_text
    assert "# " not in doc_text
    for quote in verified.quotes:
        assert quote.verbatim_text in doc_text
