"""Stage 3 + 4 verify-and-repair orchestrator for pulse generation."""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence

from src.analyze.classify import aggregate_themes, classify_reviews
from src.analyze.llm import LLMClient
from src.analyze.synthesize import compress_pulse, repair_quotes, synthesize_pulse
from src.analyze.taxonomy import induce_taxonomy
from src.config import AppSettings
from src.models import SanitizedReview, VerificationResult, VerifiedPulse
from src.sanitize.filter import (
    FilterStats,
    InsufficientDataError,
    is_quote_eligible,
    sanitize_reviews,
)
from src.verify.checks import verify_pulse


class PipelineVerificationError(RuntimeError):
    """Raised when the verify-and-repair loop cannot satisfy all deterministic gates."""

    def __init__(self, verification_result: VerificationResult) -> None:
        self.verification_result = verification_result
        summary = "; ".join(f"{err.code}: {err.detail}" for err in verification_result.errors)
        super().__init__(f"Pulse verification failed after repairs: {summary}")


def run_analysis(
    reviews: Sequence[SanitizedReview],
    llm_client: LLMClient,
    settings: AppSettings,
    *,
    window_start: dt.date,
    window_end: dt.date,
    max_repair_retries: int = 2,
) -> VerifiedPulse:
    """Execute Pass 1-3 LLM workflow and Stage 4 deterministic verify-and-repair loop."""
    if len(reviews) < settings.pipeline.quote_count:
        raise InsufficientDataError(
            f"At least {settings.pipeline.quote_count} reviews required for pulse synthesis, "
            f"got {len(reviews)}."
        )

    quote_eligible = sum(1 for r in reviews if is_quote_eligible(r))
    if quote_eligible < settings.pipeline.quote_count:
        raise InsufficientDataError(
            f"At least {settings.pipeline.quote_count} quote-eligible reviews (>= 4 words) "
            f"required, got {quote_eligible}."
        )

    themes = induce_taxonomy(
        reviews,
        llm_client,
        window_start=window_start,
        window_end=window_end,
        max_themes=settings.pipeline.max_themes,
        product_name=settings.product.name,
        max_sample=settings.pipeline.taxonomy_sample_size,
    )
    classifications, final_themes = classify_reviews(
        reviews,
        themes,
        llm_client,
        batch_size=settings.pipeline.batch_size,
        max_themes=settings.pipeline.max_themes,
    )
    all_themes, top_themes, overall_avg = aggregate_themes(
        reviews,
        classifications,
        final_themes,
        top_n=settings.pipeline.top_themes,
    )

    reviews_by_id = {r.review_id: r for r in reviews}
    draft = synthesize_pulse(
        window_start=window_start,
        window_end=window_end,
        total_reviews=len(reviews),
        avg_rating=overall_avg,
        all_themes=all_themes,
        top_themes=top_themes,
        reviews_by_id=reviews_by_id,
        llm_client=llm_client,
        settings=settings,
    )

    quote_retries = 0
    compression_retries = 0

    while True:
        verified, result = verify_pulse(draft, reviews_by_id, settings)
        if result.passed and verified is not None:
            return verified

        error_codes = {err.code for err in result.errors}

        if "NON_VERBATIM_QUOTE" in error_codes and quote_retries < max_repair_retries:
            quote_retries += 1
            draft = repair_quotes(draft, reviews_by_id, result.errors, llm_client)
            continue

        if "WORD_LIMIT_EXCEEDED" in error_codes and compression_retries < max_repair_retries:
            compression_retries += 1
            draft = compress_pulse(draft, llm_client, settings)
            continue

        raise PipelineVerificationError(result)


def analyze_from_raw(
    raw_reviews: Sequence[SanitizedReview],
    llm_client: LLMClient,
    settings: AppSettings,
    *,
    run_date: dt.date,
    window_weeks: int | None = None,
    max_repair_retries: int = 2,
) -> tuple[VerifiedPulse, FilterStats]:
    """Run Stage 2 sanitization followed by Stage 3+4 analysis and verification."""
    active_weeks = window_weeks if window_weeks is not None else settings.pipeline.window_weeks
    sanitized, stats = sanitize_reviews(
        raw_reviews,
        run_date=run_date,
        window_weeks=active_weeks,
        min_reviews=settings.pipeline.quote_count,
        min_quote_eligible=settings.pipeline.quote_count,
    )
    verified = run_analysis(
        sanitized,
        llm_client,
        settings,
        window_start=stats.window_start,
        window_end=stats.window_end,
        max_repair_retries=max_repair_retries,
    )
    return verified, stats
