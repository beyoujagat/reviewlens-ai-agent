"""Deterministic Stage 4 constraint verifier enforcing all problemStatement invariants."""

from __future__ import annotations

from collections.abc import Mapping

from src.config import AppSettings, PipelineSettings
from src.models import (
    DraftPulse,
    SanitizedReview,
    VerificationError,
    VerificationResult,
    VerifiedPulse,
)
from src.sanitize.filter import MIN_QUOTE_WORDS
from src.sanitize.pii import contains_pii
from src.verify.render import count_words, render_pulse_markdown

_TYPOGRAPHIC_TRANSLATION = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
    }
)


def normalize_quote_text(text: str) -> str:
    """Normalize whitespace and typographic quotes for strict contiguous substring matching."""
    return " ".join(text.translate(_TYPOGRAPHIC_TRANSLATION).split())


def _check_cardinality(
    draft: DraftPulse,
    pipeline: PipelineSettings,
) -> list[VerificationError]:
    errors: list[VerificationError] = []

    if len(draft.all_themes) < 1:
        errors.append(
            VerificationError(
                code="INVALID_COUNTS",
                detail="At least 1 theme is required in all_themes.",
            )
        )
    elif len(draft.all_themes) > pipeline.max_themes:
        errors.append(
            VerificationError(
                code="TOO_MANY_THEMES",
                detail=(
                    f"Found {len(draft.all_themes)} themes in all_themes; "
                    f"maximum allowed is {pipeline.max_themes}."
                ),
                offending_ids=[theme.theme_id for theme in draft.all_themes[pipeline.max_themes :]],
            )
        )

    seen_theme_ids: set[str] = set()
    duplicate_theme_ids: list[str] = []
    for theme in draft.all_themes:
        if theme.theme_id in seen_theme_ids and theme.theme_id not in duplicate_theme_ids:
            duplicate_theme_ids.append(theme.theme_id)
        seen_theme_ids.add(theme.theme_id)
    if duplicate_theme_ids:
        errors.append(
            VerificationError(
                code="INVALID_COUNTS",
                detail=f"Duplicate theme_id values in all_themes: {', '.join(duplicate_theme_ids)}.",
                offending_ids=duplicate_theme_ids,
            )
        )

    expected_top = min(pipeline.top_themes, len(draft.all_themes))
    if len(draft.top_themes) > pipeline.top_themes:
        errors.append(
            VerificationError(
                code="TOO_MANY_THEMES",
                detail=(
                    f"Found {len(draft.top_themes)} top_themes; "
                    f"maximum allowed is {pipeline.top_themes}."
                ),
                offending_ids=[theme.theme_id for theme in draft.top_themes[pipeline.top_themes :]],
            )
        )
    elif len(draft.all_themes) >= 1 and len(draft.top_themes) != expected_top:
        errors.append(
            VerificationError(
                code="INVALID_COUNTS",
                detail=(
                    f"Expected {expected_top} top_themes for {len(draft.all_themes)} themes, "
                    f"got {len(draft.top_themes)}."
                ),
                offending_ids=[theme.theme_id for theme in draft.top_themes],
            )
        )

    unknown_top = [
        theme.theme_id for theme in draft.top_themes if theme.theme_id not in seen_theme_ids
    ]
    if unknown_top:
        errors.append(
            VerificationError(
                code="INVALID_COUNTS",
                detail=f"top_themes contains theme_id(s) not in all_themes: {', '.join(unknown_top)}.",
                offending_ids=unknown_top,
            )
        )

    if len(draft.quotes) != pipeline.quote_count:
        errors.append(
            VerificationError(
                code="INVALID_COUNTS",
                detail=f"Expected exactly {pipeline.quote_count} quotes, got {len(draft.quotes)}.",
                offending_ids=[quote.review_id for quote in draft.quotes],
            )
        )

    if len(draft.action_ideas) != pipeline.action_count:
        errors.append(
            VerificationError(
                code="INVALID_COUNTS",
                detail=(
                    f"Expected exactly {pipeline.action_count} action_ideas, "
                    f"got {len(draft.action_ideas)}."
                ),
                offending_ids=[action.theme_id for action in draft.action_ideas],
            )
        )

    unknown_actions = [
        action.theme_id
        for action in draft.action_ideas
        if action.theme_id not in seen_theme_ids
    ]
    if unknown_actions:
        errors.append(
            VerificationError(
                code="INVALID_COUNTS",
                detail=(
                    "action_ideas reference theme_id(s) not present in all_themes: "
                    f"{', '.join(unknown_actions)}."
                ),
                offending_ids=unknown_actions,
            )
        )

    return errors


def _check_quotes(
    draft: DraftPulse,
    reviews_by_id: Mapping[str, SanitizedReview],
) -> list[VerificationError]:
    errors: list[VerificationError] = []
    seen_review_ids: set[str] = set()

    for quote in draft.quotes:
        if quote.review_id in seen_review_ids:
            errors.append(
                VerificationError(
                    code="NON_VERBATIM_QUOTE",
                    detail=f"Duplicate quote review_id '{quote.review_id}'; all quotes must be distinct.",
                    offending_ids=[quote.review_id],
                )
            )
            continue
        seen_review_ids.add(quote.review_id)

        source_review = reviews_by_id.get(quote.review_id)
        if source_review is None:
            errors.append(
                VerificationError(
                    code="NON_VERBATIM_QUOTE",
                    detail=f"Quote references unknown review_id '{quote.review_id}'.",
                    offending_ids=[quote.review_id],
                )
            )
            continue

        norm_quote = normalize_quote_text(quote.verbatim_text)
        norm_source = normalize_quote_text(source_review.text)

        if len(norm_quote.split()) < MIN_QUOTE_WORDS:
            errors.append(
                VerificationError(
                    code="NON_VERBATIM_QUOTE",
                    detail=(
                        f"Quote from '{quote.review_id}' has fewer than {MIN_QUOTE_WORDS} words "
                        f"({len(norm_quote.split())} words)."
                    ),
                    offending_ids=[quote.review_id],
                )
            )
            continue

        if norm_quote not in norm_source:
            errors.append(
                VerificationError(
                    code="NON_VERBATIM_QUOTE",
                    detail=(
                        f"Quote text is not a contiguous verbatim substring of review "
                        f"'{quote.review_id}'."
                    ),
                    offending_ids=[quote.review_id],
                )
            )
            continue

        if quote.store != source_review.store or quote.rating != source_review.rating:
            errors.append(
                VerificationError(
                    code="NON_VERBATIM_QUOTE",
                    detail=(
                        f"Quote metadata ({quote.store}, {quote.rating}★) does not match "
                        f"source review '{quote.review_id}' ({source_review.store}, "
                        f"{source_review.rating}★)."
                    ),
                    offending_ids=[quote.review_id],
                )
            )

    return errors


def _check_pii(draft: DraftPulse, rendered_note: str) -> list[VerificationError]:
    errors: list[VerificationError] = []
    matched_rules: list[str] = []
    offending_ids: list[str] = []

    note_hits = contains_pii(rendered_note)
    for hit in note_hits:
        if hit not in matched_rules:
            matched_rules.append(hit)

    for theme in draft.all_themes:
        theme_hits = contains_pii(f"{theme.label} {theme.summary}")
        if theme_hits:
            offending_ids.append(theme.theme_id)
            for hit in theme_hits:
                if hit not in matched_rules:
                    matched_rules.append(hit)

    if matched_rules:
        errors.append(
            VerificationError(
                code="PII_DETECTED",
                detail=f"PII pattern(s) detected in pulse output: {', '.join(matched_rules)}.",
                offending_ids=offending_ids,
            )
        )

    return errors


def _check_word_budget(
    rendered_note: str,
    max_words: int,
) -> tuple[int, list[VerificationError]]:
    word_count = count_words(rendered_note)
    if word_count > max_words:
        delta = word_count - max_words
        return word_count, [
            VerificationError(
                code="WORD_LIMIT_EXCEEDED",
                detail=(
                    f"Rendered note has {word_count} words, exceeding the {max_words}-word "
                    f"limit by {delta} words."
                ),
            )
        ]
    return word_count, []


def verify_pulse(
    draft: DraftPulse,
    reviews_by_id: Mapping[str, SanitizedReview],
    settings: AppSettings | None = None,
) -> tuple[VerifiedPulse | None, VerificationResult]:
    """Run all deterministic Stage 4 verification gates and return VerifiedPulse on pass."""
    pipeline = settings.pipeline if settings is not None else PipelineSettings()
    product_name = settings.product.name if settings is not None else "Groww"

    rendered_note = render_pulse_markdown(draft, product_name=product_name)
    errors: list[VerificationError] = []
    errors.extend(_check_cardinality(draft, pipeline))
    errors.extend(_check_quotes(draft, reviews_by_id))
    errors.extend(_check_pii(draft, rendered_note))
    word_count, word_errors = _check_word_budget(rendered_note, pipeline.max_words)
    errors.extend(word_errors)

    if errors:
        return None, VerificationResult(passed=False, errors=errors)

    verified = VerifiedPulse(
        window_start=draft.window_start,
        window_end=draft.window_end,
        total_reviews_analyzed=draft.total_reviews_analyzed,
        avg_rating=draft.avg_rating,
        all_themes=draft.all_themes,
        top_themes=draft.top_themes,
        quotes=draft.quotes,
        action_ideas=draft.action_ideas,
        rendered_note=rendered_note,
        word_count=word_count,
    )
    return verified, VerificationResult(passed=True, errors=[])
