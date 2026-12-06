"""Pass 2: Batch review classification and deterministic theme aggregation/ranking."""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Sequence

from pydantic import BaseModel

from src.analyze.llm import LLMClient
from src.models import (
    ReviewClassification,
    SanitizedReview,
    ThemeDefinition,
    ThemeSummary,
)
from src.sanitize.filter import is_quote_eligible
from src.sanitize.pii import contains_redaction_placeholder


class ClassificationBatchResponse(BaseModel):
    """Structured LLM output schema for a Pass 2 classification batch."""

    classifications: list[ReviewClassification]


def _classify_chunk(
    chunk: Sequence[SanitizedReview],
    themes: Sequence[ThemeDefinition],
    llm_client: LLMClient,
) -> dict[str, str]:
    valid_review_ids = {r.review_id for r in chunk}
    valid_theme_ids = {t.theme_id for t in themes}

    themes_payload = [t.model_dump() for t in themes]
    reviews_payload = [
        {
            "review_id": r.review_id,
            "rating": r.rating,
            "title": r.title,
            "text": r.text,
        }
        for r in chunk
    ]

    system_prompt = (
        "Assign every input review to exactly ONE primary `theme_id` from the provided taxonomy. "
        "Use ONLY the exact `review_id`s and `theme_id`s provided. Every input `review_id` must "
        "appear once in `classifications`."
    )
    user_prompt = (
        f"Taxonomy:\n{json.dumps(themes_payload, ensure_ascii=False)}\n\n"
        f"Reviews to classify ({len(reviews_payload)}):\n"
        f"{json.dumps(reviews_payload, ensure_ascii=False)}"
    )

    response = llm_client.complete_json(system_prompt, user_prompt, ClassificationBatchResponse)

    assigned: dict[str, str] = {}
    for item in response.classifications:
        if (
            item.review_id in valid_review_ids
            and item.theme_id in valid_theme_ids
            and item.review_id not in assigned
        ):
            assigned[item.review_id] = item.theme_id
    return assigned


def _pick_or_add_catchall_theme(
    themes: list[ThemeDefinition],
    max_themes: int,
) -> tuple[str, list[ThemeDefinition]]:
    for theme in themes:
        if any(tok in theme.theme_id for tok in ("other", "unclear", "general", "ux")):
            return theme.theme_id, themes
    if len(themes) < max_themes:
        catchall = ThemeDefinition(
            theme_id="other_unclear",
            label="Other & General Feedback",
            description="Reviews that do not cleanly fit the primary product themes.",
        )
        return catchall.theme_id, [*themes, catchall]
    return themes[-1].theme_id, themes


def classify_reviews(
    reviews: Sequence[SanitizedReview],
    themes: Sequence[ThemeDefinition],
    llm_client: LLMClient,
    *,
    batch_size: int = 20,
    max_themes: int = 5,
) -> tuple[list[ReviewClassification], list[ThemeDefinition]]:
    """Classify all reviews into Pass 1 themes in deterministic batches with 1 retry on misses."""
    if not reviews:
        raise ValueError("Cannot classify an empty review list.")
    if not themes:
        raise ValueError("Cannot classify without at least one theme.")

    working_themes = list(themes)
    assigned_all: dict[str, str] = {}

    for start in range(0, len(reviews), batch_size):
        chunk = list(reviews[start : start + batch_size])
        chunk_assigned = _classify_chunk(chunk, working_themes, llm_client)
        assigned_all.update(chunk_assigned)

        missing = [r for r in chunk if r.review_id not in chunk_assigned]
        if missing:
            retry_assigned = _classify_chunk(missing, working_themes, llm_client)
            assigned_all.update(retry_assigned)

    still_missing = [r for r in reviews if r.review_id not in assigned_all]
    if still_missing:
        catchall_id, working_themes = _pick_or_add_catchall_theme(working_themes, max_themes)
        for review in still_missing:
            assigned_all[review.review_id] = catchall_id

    ordered = [
        ReviewClassification(review_id=r.review_id, theme_id=assigned_all[r.review_id])
        for r in reviews
    ]
    return ordered, working_themes


def aggregate_themes(
    reviews: Sequence[SanitizedReview],
    classifications: Sequence[ReviewClassification],
    themes: Sequence[ThemeDefinition],
    *,
    top_n: int = 3,
    max_sample_ids: int = 15,
) -> tuple[list[ThemeSummary], list[ThemeSummary], float]:
    """Compute exact theme counts, percentages, ratings, and deterministic Top-N ranking."""
    if not reviews:
        raise ValueError("Cannot aggregate themes for empty review list.")

    reviews_by_id = {r.review_id: r for r in reviews}
    theme_reviews: dict[str, list[SanitizedReview]] = defaultdict(list)

    for item in classifications:
        review = reviews_by_id.get(item.review_id)
        if review is not None:
            theme_reviews[item.theme_id].append(review)

    total = len(reviews)
    summaries: list[ThemeSummary] = []

    for theme in themes:
        bucket = theme_reviews.get(theme.theme_id, [])
        if not bucket:
            continue
        count = len(bucket)
        share_pct = round((count / total) * 100.0, 2)
        avg_rating = round(sum(r.rating for r in bucket) / count, 2)

        # Prefer quote-eligible, unredacted, recent, 10..60 word reviews as representatives.
        ranked_samples = sorted(
            bucket,
            key=lambda r: (
                0 if is_quote_eligible(r) else 1,
                1 if contains_redaction_placeholder(r.text) else 0,
                0 if 10 <= len(r.text.split()) <= 60 else 1,
                -r.date.toordinal(),
                r.review_id,
            ),
        )
        summaries.append(
            ThemeSummary(
                theme_id=theme.theme_id,
                label=theme.label,
                review_count=count,
                share_pct=share_pct,
                avg_rating=avg_rating,
                summary="",
                sample_review_ids=[r.review_id for r in ranked_samples[:max_sample_ids]],
            )
        )

    if not summaries:
        raise ValueError("No reviews mapped to any theme during aggregation.")

    # Deterministic tie-break: higher volume first, then lower avg_rating (higher pain), then id.
    ranked = sorted(summaries, key=lambda s: (-s.review_count, s.avg_rating, s.theme_id))
    top_themes = ranked[: min(top_n, len(ranked))]
    overall_avg = round(sum(r.rating for r in reviews) / total, 2)
    return ranked, top_themes, overall_avg
