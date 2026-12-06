"""Deterministic date windowing, deduplication, and sanitization orchestration."""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence

from pydantic import BaseModel, Field

from src.models import SanitizedReview
from src.sanitize.pii import scrub_review

MIN_WINDOW_WEEKS = 8
MAX_WINDOW_WEEKS = 12
MIN_QUOTE_WORDS = 4


class InsufficientDataError(ValueError):
    """Raised when too few in-window or quote-eligible reviews remain after filtering."""


class FilterStats(BaseModel):
    """Audit metrics collected during Stage 2 windowing, dedup, and PII scrubbing."""

    window_start: dt.date
    window_end: dt.date
    window_weeks: int
    total_input: int = 0
    excluded_before_window: int = 0
    excluded_future: int = 0
    excluded_duplicates: int = 0
    excluded_text_duplicates: int = 0
    retained_total: int = 0
    short_reviews: int = 0
    quote_eligible_count: int = 0
    pii_scrubbed_reviews: int = 0
    pii_rule_hits: dict[str, int] = Field(default_factory=dict)
    weekly_counts: dict[str, int] = Field(default_factory=dict)


def is_quote_eligible(review: SanitizedReview) -> bool:
    """Return True if ``review.text`` has enough words to supply a >=4-word verbatim quote."""
    return len(review.text.split()) >= MIN_QUOTE_WORDS


def is_short_review(review: SanitizedReview) -> bool:
    """Return True for rating-only or ultra-short reviews (<3 words in both title and text)."""
    return len(review.text.split()) < 3 and len(review.title.split()) < 3


def _normalized_text_key(text: str) -> str:
    return " ".join(text.split()).casefold()


def _week_bucket_key(review_date: dt.date, window_start: dt.date) -> str:
    offset_days = (review_date - window_start).days
    bucket_start = window_start + dt.timedelta(days=(offset_days // 7) * 7)
    return bucket_start.isoformat()


def _validate_window_weeks(window_weeks: int) -> None:
    if not (MIN_WINDOW_WEEKS <= window_weeks <= MAX_WINDOW_WEEKS):
        raise ValueError(
            f"window_weeks must be between {MIN_WINDOW_WEEKS} and {MAX_WINDOW_WEEKS}, "
            f"got {window_weeks}"
        )


def _run_filter_pipeline(
    reviews: Sequence[SanitizedReview],
    run_date: dt.date,
    window_weeks: int,
    *,
    apply_pii_scrub: bool,
    dedupe_normalized_text: bool,
) -> tuple[list[SanitizedReview], FilterStats]:
    _validate_window_weeks(window_weeks)
    window_start = run_date - dt.timedelta(weeks=window_weeks)

    stats = FilterStats(
        window_start=window_start,
        window_end=run_date,
        window_weeks=window_weeks,
        total_input=len(reviews),
    )

    seen_ids: set[str] = set()
    seen_texts: set[str] = set()
    retained: list[SanitizedReview] = []

    for review in reviews:
        if review.date < window_start:
            stats.excluded_before_window += 1
            continue
        if review.date > run_date:
            stats.excluded_future += 1
            continue
        if review.review_id in seen_ids:
            stats.excluded_duplicates += 1
            continue
        seen_ids.add(review.review_id)

        current = review
        if apply_pii_scrub:
            current, hits = scrub_review(current)
            if hits:
                stats.pii_scrubbed_reviews += 1
                for rule_name in hits:
                    stats.pii_rule_hits[rule_name] = stats.pii_rule_hits.get(rule_name, 0) + 1

        if dedupe_normalized_text:
            norm_text = _normalized_text_key(current.text)
            # Only collapse multi-word text so rating-only / empty reviews remain counted (ING-05).
            if len(norm_text.split()) >= 3:
                if norm_text in seen_texts:
                    stats.excluded_text_duplicates += 1
                    continue
                seen_texts.add(norm_text)

        retained.append(current)
        if is_short_review(current):
            stats.short_reviews += 1
        if is_quote_eligible(current):
            stats.quote_eligible_count += 1

        bucket_key = _week_bucket_key(current.date, window_start)
        stats.weekly_counts[bucket_key] = stats.weekly_counts.get(bucket_key, 0) + 1

    stats.retained_total = len(retained)
    stats.weekly_counts = dict(sorted(stats.weekly_counts.items()))
    return retained, stats


def filter_reviews(
    reviews: Sequence[SanitizedReview],
    run_date: dt.date,
    window_weeks: int = 12,
    *,
    dedupe_normalized_text: bool = True,
) -> tuple[list[SanitizedReview], FilterStats]:
    """Filter reviews to ``[run_date - window_weeks, run_date]`` and deduplicate them."""
    return _run_filter_pipeline(
        reviews,
        run_date=run_date,
        window_weeks=window_weeks,
        apply_pii_scrub=False,
        dedupe_normalized_text=dedupe_normalized_text,
    )


def sanitize_reviews(
    reviews: Sequence[SanitizedReview],
    run_date: dt.date,
    window_weeks: int = 12,
    *,
    dedupe_normalized_text: bool = True,
    min_reviews: int = 1,
    min_quote_eligible: int = 0,
) -> tuple[list[SanitizedReview], FilterStats]:
    """Run Stage 2 windowing, PII scrubbing, deduplication, and data-sufficiency checks."""
    sanitized, stats = _run_filter_pipeline(
        reviews,
        run_date=run_date,
        window_weeks=window_weeks,
        apply_pii_scrub=True,
        dedupe_normalized_text=dedupe_normalized_text,
    )
    if len(sanitized) < min_reviews:
        raise InsufficientDataError(
            f"Only {len(sanitized)} in-window reviews remain between {stats.window_start} "
            f"and {stats.window_end}; at least {min_reviews} required."
        )
    if stats.quote_eligible_count < min_quote_eligible:
        raise InsufficientDataError(
            f"Only {stats.quote_eligible_count} quote-eligible reviews (>= {MIN_QUOTE_WORDS} "
            f"words) remain; at least {min_quote_eligible} required."
        )
    return sanitized, stats
