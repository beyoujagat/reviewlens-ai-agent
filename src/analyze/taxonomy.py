"""Pass 1: Stratified review sampling and <=5 theme taxonomy induction."""

from __future__ import annotations

import datetime as dt
import json
import re
from collections import defaultdict
from collections.abc import Sequence

from pydantic import BaseModel, Field

from src.analyze.llm import LLMClient
from src.models import SanitizedReview, ThemeDefinition

_SLUG_RE = re.compile(r"[^a-z0-9]+")


class TaxonomyResponse(BaseModel):
    """Structured LLM output schema for Pass 1 theme discovery."""

    themes: list[ThemeDefinition] = Field(min_length=1, max_length=5)


def _rating_bucket(rating: int) -> str:
    if rating <= 2:
        return "low"
    if rating == 3:
        return "mid"
    return "high"


def _slugify_theme_id(raw_id: str, fallback_label: str, index: int) -> str:
    candidate = _SLUG_RE.sub("_", raw_id.strip().lower()).strip("_")
    if not candidate:
        candidate = _SLUG_RE.sub("_", fallback_label.strip().lower()).strip("_")
    return candidate or f"theme_{index}"


def build_stratified_sample(
    reviews: Sequence[SanitizedReview],
    window_start: dt.date,
    window_end: dt.date,
    *,
    max_sample: int = 60,
) -> list[SanitizedReview]:
    """Select up to ``max_sample`` reviews balanced across store, rating bucket, and window half."""
    if len(reviews) <= max_sample:
        return sorted(reviews, key=lambda r: (-r.date.toordinal(), r.review_id))

    midpoint = window_start + (window_end - window_start) // 2
    strata: dict[tuple[str, str, str], list[SanitizedReview]] = defaultdict(list)
    for review in reviews:
        half = "recent" if review.date >= midpoint else "older"
        key = (review.store, _rating_bucket(review.rating), half)
        strata[key].append(review)

    for bucket in strata.values():
        bucket.sort(
            key=lambda r: (
                -int(bool(r.text.strip())),
                -len(r.text.split()),
                -r.date.toordinal(),
                r.review_id,
            )
        )

    ordered_keys = sorted(strata.keys())
    sample: list[SanitizedReview] = []
    offsets = {key: 0 for key in ordered_keys}

    while len(sample) < max_sample:
        added_in_round = False
        for key in ordered_keys:
            idx = offsets[key]
            bucket = strata[key]
            if idx < len(bucket):
                sample.append(bucket[idx])
                offsets[key] = idx + 1
                added_in_round = True
                if len(sample) >= max_sample:
                    break
        if not added_in_round:
            break

    return sample


def induce_taxonomy(
    reviews: Sequence[SanitizedReview],
    llm_client: LLMClient,
    window_start: dt.date,
    window_end: dt.date,
    *,
    max_themes: int = 5,
    product_name: str = "Groww",
    max_sample: int = 60,
) -> list[ThemeDefinition]:
    """Run Pass 1 taxonomy induction on a stratified sample of sanitized reviews."""
    if not reviews:
        raise ValueError("Cannot induce taxonomy from empty review list.")

    sample = build_stratified_sample(
        reviews,
        window_start=window_start,
        window_end=window_end,
        max_sample=max_sample,
    )

    sample_payload = [
        {
            "review_id": r.review_id,
            "store": r.store,
            "rating": r.rating,
            "date": r.date.isoformat(),
            "title": r.title,
            "text": r.text,
        }
        for r in sample
    ]

    system_prompt = (
        f"You are a senior product analyst clustering public app store reviews for {product_name}. "
        f"Identify between 3 and {max_themes} mutually exclusive, non-overlapping primary themes "
        "(or fewer only if the sample clearly reflects fewer distinct topics; never exceed "
        f"{max_themes}). Use Groww-relevant product areas when supported by the reviews "
        "(such as Onboarding & KYC, Payments & UPI, Order Execution & Pricing, Withdrawals & "
        "Settlements, Statements, Tax & App UX), adapting labels and descriptions strictly to what "
        "actually appears in the sample. Assign each theme a stable lowercase snake_case slug "
        "`theme_id`."
    )
    user_prompt = (
        f"Review window: {window_start.isoformat()} to {window_end.isoformat()}.\n"
        f"Stratified sample ({len(sample_payload)} reviews):\n"
        f"{json.dumps(sample_payload, ensure_ascii=False)}"
    )

    response = llm_client.complete_json(system_prompt, user_prompt, TaxonomyResponse)

    normalized: list[ThemeDefinition] = []
    seen_ids: set[str] = set()
    for idx, theme in enumerate(response.themes[:max_themes], start=1):
        slug = _slugify_theme_id(theme.theme_id, theme.label, idx)
        if slug in seen_ids:
            slug = f"{slug}_{idx}"
        seen_ids.add(slug)
        normalized.append(
            ThemeDefinition(
                theme_id=slug,
                label=" ".join(theme.label.split()),
                description=" ".join(theme.description.split()),
            )
        )

    return normalized
