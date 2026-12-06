"""Tests for Phase 2 windowing, deduplication, and deterministic fintech PII scrubbing."""

from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest

from src.ingest import compute_review_id, load_from_path, save_public_snapshot
from src.models import SanitizedReview
from src.sanitize import (
    InsufficientDataError,
    contains_pii,
    contains_redaction_placeholder,
    filter_reviews,
    is_quote_eligible,
    is_short_review,
    sanitize_reviews,
    scrub_pii,
    scrub_review,
)

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


def _make_review(
    *,
    review_date: dt.date = dt.date(2026, 12, 1),
    store: str = "play_store",
    rating: int = 1,
    title: str = "Sample title",
    text: str = "UPI payment failed while placing order today",
    review_id: str | None = None,
) -> SanitizedReview:
    rid = review_id or compute_review_id(store, review_date, title, text)  # type: ignore[arg-type]
    return SanitizedReview(
        review_id=rid,
        store=store,  # type: ignore[arg-type]
        rating=rating,  # type: ignore[arg-type]
        title=title,
        text=text,
        date=review_date,
    )


def test_filter_reviews_date_window_boundaries() -> None:
    run_date = dt.date(2026, 12, 5)
    window_start = run_date - dt.timedelta(weeks=12)  # 2026-09-12

    on_start = _make_review(review_date=window_start, text="Review exactly on window start boundary")
    on_end = _make_review(review_date=run_date, text="Review exactly on run date boundary")
    one_day_before = _make_review(
        review_date=window_start - dt.timedelta(days=1),
        text="Review one day too old for window",
    )
    future_review = _make_review(
        review_date=run_date + dt.timedelta(days=1),
        text="Corrupted future dated review anomaly",
    )

    retained, stats = filter_reviews(
        [on_start, on_end, one_day_before, future_review],
        run_date=run_date,
        window_weeks=12,
    )

    assert [r.review_id for r in retained] == [on_start.review_id, on_end.review_id]
    assert stats.window_start == dt.date(2026, 9, 12)
    assert stats.window_end == dt.date(2026, 12, 5)
    assert stats.total_input == 4
    assert stats.excluded_before_window == 1
    assert stats.excluded_future == 1
    assert stats.retained_total == 2
    assert sum(stats.weekly_counts.values()) == 2


def test_filter_reviews_rejects_out_of_range_window_weeks() -> None:
    with pytest.raises(ValueError, match="window_weeks"):
        filter_reviews([], run_date=dt.date(2026, 12, 5), window_weeks=7)
    with pytest.raises(ValueError, match="window_weeks"):
        filter_reviews([], run_date=dt.date(2026, 12, 5), window_weeks=13)


def test_dedup_exact_id_and_repeated_normalized_text() -> None:
    r1 = _make_review(
        review_date=dt.date(2026, 12, 3),
        text="Charts froze at market open during expiry",
    )
    r1_exact_dup = _make_review(
        review_date=dt.date(2026, 12, 3),
        text="Charts froze at market open during expiry",
    )
    r1_cross_day_spam = _make_review(
        review_date=dt.date(2026, 12, 4),
        store="app_store",
        text="  Charts  froze at market   open during expiry ",
    )
    r2 = _make_review(
        review_date=dt.date(2026, 12, 2),
        text="UPI autopay mandate skipped despite sufficient bank balance",
    )

    retained, stats = filter_reviews(
        [r1, r1_exact_dup, r1_cross_day_spam, r2],
        run_date=dt.date(2026, 12, 5),
        window_weeks=12,
    )

    assert [r.review_id for r in retained] == [r1.review_id, r2.review_id]
    assert stats.excluded_duplicates == 1
    assert stats.excluded_text_duplicates == 1
    assert stats.retained_total == 2


def test_short_and_rating_only_reviews_retained_but_not_quote_eligible() -> None:
    empty_text = _make_review(review_date=dt.date(2026, 12, 4), title="", text="")
    emoji_only = _make_review(review_date=dt.date(2026, 12, 3), title="", text="👍")
    one_word = _make_review(review_date=dt.date(2026, 12, 2), title="", text="Good")
    three_words = _make_review(review_date=dt.date(2026, 12, 1), title="", text="Nice SIP app")
    four_words = _make_review(
        review_date=dt.date(2026, 11, 30),
        title="Great",
        text="Smooth SIP setup process",
    )

    retained, stats = filter_reviews(
        [empty_text, emoji_only, one_word, three_words, four_words],
        run_date=dt.date(2026, 12, 5),
        window_weeks=12,
    )

    assert len(retained) == 5
    assert stats.short_reviews == 3
    assert stats.quote_eligible_count == 1
    assert not is_quote_eligible(empty_text)
    assert not is_quote_eligible(three_words)
    assert is_quote_eligible(four_words)
    assert is_short_review(empty_text)
    assert is_short_review(one_word)
    assert not is_short_review(four_words)


def test_sanitize_reviews_insufficient_data_errors() -> None:
    old = _make_review(review_date=dt.date(2026, 8, 1), text="Old out of window review")
    with pytest.raises(InsufficientDataError):
        sanitize_reviews([old], run_date=dt.date(2026, 12, 5), window_weeks=12, min_reviews=1)

    short = _make_review(review_date=dt.date(2026, 12, 4), title="", text="Good")
    with pytest.raises(InsufficientDataError):
        sanitize_reviews(
            [short],
            run_date=dt.date(2026, 12, 5),
            window_weeks=12,
            min_reviews=1,
            min_quote_eligible=3,
        )


@pytest.mark.parametrize(
    ("raw", "expected_clean", "expected_rules"),
    [
        (
            "Check https://groww.in/ticket?id=98765432&user=@rahul now",
            "Check [URL] now",
            ["URL"],
        ),
        (
            "Reply on rahul.test+kyc@gmail.com immediately",
            "Reply on [EMAIL] immediately",
            ["EMAIL"],
        ),
        (
            "Sent money to user@okhdfcbank and 9876543210@paytm",
            "Sent money to [UPI_ID] and [UPI_ID]",
            ["UPI_ID"],
        ),
        (
            "My PAN ABCDE1234F and lowercase abcde1234f are stuck",
            "My PAN [ID] and lowercase [ID] are stuck",
            ["PAN"],
        ),
        (
            "Call +91 9876543210 or +91-9876543210 or 09876543210 or 9876543210",
            "Call [PHONE] or [PHONE] or [PHONE] or [PHONE]",
            ["PHONE"],
        ),
        (
            "US support +1-555-123-4567 and spaced 98765 43210",
            "US support [PHONE] and spaced [PHONE]",
            ["PHONE"],
        ),
        (
            "Aadhaar 123456789012, spaced 1234 5678 9012, dashed 7890-1234-5678, order 12345678",
            "Aadhaar [ID], spaced [ID], dashed [ID], order [ID]",
            ["ID"],
        ),
        (
            "Ping @rahul_k or @groww_support for help",
            "Ping [HANDLE] or [HANDLE] for help",
            ["HANDLE"],
        ),
    ],
)
def test_scrub_pii_all_seven_patterns(
    raw: str,
    expected_clean: str,
    expected_rules: list[str],
) -> None:
    cleaned, rules = scrub_pii(raw)
    assert cleaned == expected_clean
    assert rules == expected_rules
    assert contains_pii(cleaned) == []
    assert contains_redaction_placeholder(cleaned)


def test_scrub_pii_preserves_fintech_terms_and_dates() -> None:
    safe_text = (
        "SIP of ₹5000 and ₹1,00,000 lumpsum (Rs. 50000, Rs. 1,50,000, ₹10000000) "
        "on NSE/BSE with T+1 settlement, NAV updates 24x7, IPO allotment 2026 "
        "for FY 2025-2026 on 2026-11-14 (14-11-2026)."
    )
    cleaned, rules = scrub_pii(safe_text)
    assert cleaned == safe_text
    assert rules == []
    assert contains_pii(safe_text) == []
    assert not contains_redaction_placeholder(safe_text)


def test_scrub_review_cleans_both_title_and_text() -> None:
    review = _make_review(
        title="Call 9876543210 @groww_help",
        text="Email rahul@gmail.com about PAN ABCDE1234F and UPI rahul@okaxis",
    )
    cleaned, hits = scrub_review(review)
    assert cleaned.review_id == review.review_id
    assert cleaned.title == "Call [PHONE] [HANDLE]"
    assert cleaned.text == "Email [EMAIL] about PAN [ID] and UPI [UPI_ID]"
    assert set(hits) == {"EMAIL", "UPI_ID", "PAN", "PHONE", "HANDLE"}
    assert contains_pii(cleaned.title) == []
    assert contains_pii(cleaned.text) == []


def test_sample_reviews_fixture_end_to_end_sanitization() -> None:
    reviews, ingest_stats = load_from_path(FIXTURES_DIR / "sample_reviews.json")
    assert ingest_stats.accepted_rows == 52

    sanitized, filter_stats = sanitize_reviews(
        reviews,
        run_date=dt.date(2026, 12, 5),
        window_weeks=12,
        min_reviews=1,
        min_quote_eligible=3,
    )

    assert filter_stats.excluded_before_window == 5
    assert filter_stats.excluded_future == 0
    assert filter_stats.excluded_duplicates == 3
    assert filter_stats.retained_total == 44
    assert filter_stats.pii_scrubbed_reviews == 4
    assert filter_stats.pii_rule_hits == {"PAN": 1, "EMAIL": 1, "UPI_ID": 1, "PHONE": 1}

    for review in sanitized:
        assert dt.date(2026, 9, 12) <= review.date <= dt.date(2026, 12, 5)
        assert contains_pii(review.title) == []
        assert contains_pii(review.text) == []

    all_text = "\n".join(r.text for r in sanitized)
    assert "₹1,500" in all_text
    assert "T+1" in all_text
    assert "SIP" in all_text
    assert "IPO" in all_text


def test_save_public_snapshot_scrubs_pii_before_writing_disk(tmp_path: Path) -> None:
    dirty = _make_review(
        title="Urgent @rahul_k",
        text="My PAN ABCDE1234F and phone +91 9876543210 leaked",
    )
    out_path = save_public_snapshot([dirty], tmp_path / "cache", dt.date(2026, 12, 5))
    raw_disk_text = out_path.read_text(encoding="utf-8")

    assert "ABCDE1234F" not in raw_disk_text
    assert "9876543210" not in raw_disk_text
    assert "@rahul_k" not in raw_disk_text
    assert "[ID]" in raw_disk_text
    assert "[PHONE]" in raw_disk_text
    assert "[HANDLE]" in raw_disk_text
