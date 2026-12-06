"""Pass 3: Pulse synthesis, targeted quote repair, and read-only-quote compression."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence

from pydantic import BaseModel, Field

from src.analyze.llm import LLMClient
from src.config import AppSettings
from src.models import (
    ActionIdea,
    DraftPulse,
    QuoteCandidate,
    SanitizedReview,
    ThemeSummary,
    VerificationError,
)
from src.sanitize.filter import is_quote_eligible
from src.sanitize.pii import contains_redaction_placeholder
from src.verify.checks import normalize_quote_text
from src.verify.render import count_words, render_pulse_markdown


class ThemeSynthesisItem(BaseModel):
    """One-sentence synthesis for a single Top theme."""

    theme_id: str = Field(min_length=1)
    summary: str = Field(min_length=1)


class DraftQuoteSelection(BaseModel):
    """LLM quote selection referencing an exact source review_id and verbatim substring."""

    review_id: str = Field(min_length=1)
    verbatim_text: str = Field(min_length=1)


class DraftPulseContent(BaseModel):
    """Structured LLM output for Pass 3 pulse synthesis."""

    theme_summaries: list[ThemeSynthesisItem] = Field(min_length=1, max_length=3)
    quotes: list[DraftQuoteSelection] = Field(min_length=3, max_length=3)
    action_ideas: list[ActionIdea] = Field(min_length=3, max_length=3)


class QuoteReplacementResponse(BaseModel):
    """Structured LLM output for targeted quote replacement."""

    quotes: list[DraftQuoteSelection] = Field(min_length=1, max_length=3)


class CompressionResponse(BaseModel):
    """Structured LLM output for compressing summaries/actions without touching quotes."""

    theme_summaries: list[ThemeSynthesisItem] = Field(min_length=1, max_length=3)
    action_ideas: list[ActionIdea] = Field(min_length=3, max_length=3)


def collect_quote_candidates(
    top_themes: Sequence[ThemeSummary],
    reviews_by_id: Mapping[str, SanitizedReview],
    *,
    per_theme_limit: int = 15,
    exclude_ids: set[str] | None = None,
) -> list[dict[str, object]]:
    """Collect up to ``per_theme_limit`` quote-eligible candidate reviews per top theme."""
    excluded = exclude_ids or set()
    seen_ids: set[str] = set()
    candidates: list[dict[str, object]] = []

    for theme in top_themes:
        added_for_theme = 0
        for rid in theme.sample_review_ids:
            if rid in excluded or rid in seen_ids:
                continue
            review = reviews_by_id.get(rid)
            if review is None or not is_quote_eligible(review):
                continue
            seen_ids.add(rid)
            candidates.append(
                {
                    "theme_id": theme.theme_id,
                    "review_id": review.review_id,
                    "store": review.store,
                    "rating": review.rating,
                    "date": review.date.isoformat(),
                    "text": review.text,
                }
            )
            added_for_theme += 1
            if added_for_theme >= per_theme_limit:
                break

    if len(candidates) < 3:
        fallback = sorted(
            (
                r
                for r in reviews_by_id.values()
                if r.review_id not in excluded
                and r.review_id not in seen_ids
                and is_quote_eligible(r)
            ),
            key=lambda r: (
                1 if contains_redaction_placeholder(r.text) else 0,
                0 if 10 <= len(r.text.split()) <= 60 else 1,
                -r.date.toordinal(),
                r.review_id,
            ),
        )
        for review in fallback:
            seen_ids.add(review.review_id)
            candidates.append(
                {
                    "theme_id": top_themes[0].theme_id,
                    "review_id": review.review_id,
                    "store": review.store,
                    "rating": review.rating,
                    "date": review.date.isoformat(),
                    "text": review.text,
                }
            )
            if len(candidates) >= per_theme_limit:
                break

    return candidates


def _to_quote_candidates(
    selections: Sequence[DraftQuoteSelection],
    reviews_by_id: Mapping[str, SanitizedReview],
) -> list[QuoteCandidate]:
    result: list[QuoteCandidate] = []
    for sel in selections:
        source = reviews_by_id.get(sel.review_id)
        store = source.store if source is not None else "play_store"
        rating = source.rating if source is not None else 1
        result.append(
            QuoteCandidate(
                review_id=sel.review_id,
                store=store,
                rating=rating,
                verbatim_text=" ".join(sel.verbatim_text.split()),
            )
        )
    return result


def _apply_theme_summaries(
    all_themes: Sequence[ThemeSummary],
    top_themes: Sequence[ThemeSummary],
    summaries: Sequence[ThemeSynthesisItem],
) -> tuple[list[ThemeSummary], list[ThemeSummary]]:
    by_id = {item.theme_id: " ".join(item.summary.split()) for item in summaries}
    updated_all = [
        theme.model_copy(update={"summary": by_id[theme.theme_id]})
        if theme.theme_id in by_id
        else theme
        for theme in all_themes
    ]
    updated_top = [
        theme.model_copy(update={"summary": by_id[theme.theme_id]})
        if theme.theme_id in by_id
        else theme
        for theme in top_themes
    ]
    return updated_all, updated_top


def synthesize_pulse(
    *,
    window_start,
    window_end,
    total_reviews: int,
    avg_rating: float,
    all_themes: Sequence[ThemeSummary],
    top_themes: Sequence[ThemeSummary],
    reviews_by_id: Mapping[str, SanitizedReview],
    llm_client: LLMClient,
    settings: AppSettings,
) -> DraftPulse:
    """Run Pass 3 pulse synthesis to produce an initial DraftPulse."""
    candidates = collect_quote_candidates(top_themes, reviews_by_id, per_theme_limit=15)
    top_stats = [
        {
            "theme_id": t.theme_id,
            "label": t.label,
            "review_count": t.review_count,
            "share_pct": t.share_pct,
            "avg_rating": t.avg_rating,
        }
        for t in top_themes
    ]

    system_prompt = (
        f"You are writing a concise weekly product review pulse for {settings.product.name}. "
        f"Keep the total rendered note within {settings.pipeline.target_draft_words} words "
        f"(strict hard cap {settings.pipeline.max_words} words including Markdown formatting). "
        "Requirements:\n"
        "1. `theme_summaries`: 1 crisp summary sentence per top theme (<= 18 words each).\n"
        "2. `quotes`: exactly 3 verbatim quotes from 3 DISTINCT `review_id`s (ideally 1 per top "
        "theme). Each `verbatim_text` MUST be an exact, contiguous character-for-character "
        "substring of that review's `text` (>= 4 words and <= 20 words; NO ellipsis `...` stitching, "
        "NO paraphrasing).\n"
        "3. `action_ideas`: exactly 3 concrete next steps (<= 16 words each) referencing valid "
        "`theme_id`s, tagged with audience `Product/Growth`, `Support`, or `Leadership`."
    )
    user_prompt = (
        f"Window: {window_start.isoformat()} to {window_end.isoformat()}\n"
        f"Total reviews: {total_reviews} | Overall avg rating: {avg_rating:.1f}\n\n"
        f"Top themes:\n{json.dumps(top_stats, ensure_ascii=False)}\n\n"
        f"Representative candidate reviews:\n{json.dumps(candidates, ensure_ascii=False)}"
    )

    content = llm_client.complete_json(system_prompt, user_prompt, DraftPulseContent)
    updated_all, updated_top = _apply_theme_summaries(
        all_themes, top_themes, content.theme_summaries
    )
    quotes = _to_quote_candidates(content.quotes, reviews_by_id)

    return DraftPulse(
        window_start=window_start,
        window_end=window_end,
        total_reviews_analyzed=total_reviews,
        avg_rating=avg_rating,
        all_themes=updated_all,
        top_themes=updated_top,
        quotes=quotes,
        action_ideas=list(content.action_ideas),
    )


def _identify_failing_quote_indices(
    quotes: Sequence[QuoteCandidate],
    reviews_by_id: Mapping[str, SanitizedReview],
) -> list[int]:
    seen_valid: set[str] = set()
    failing_indices: list[int] = []
    for idx, quote in enumerate(quotes):
        source = reviews_by_id.get(quote.review_id)
        is_valid_match = (
            source is not None
            and quote.review_id not in seen_valid
            and len(normalize_quote_text(quote.verbatim_text).split()) >= 4
            and normalize_quote_text(quote.verbatim_text) in normalize_quote_text(source.text)
            and quote.store == source.store
            and quote.rating == source.rating
        )
        if is_valid_match:
            seen_valid.add(quote.review_id)
        else:
            failing_indices.append(idx)
    return failing_indices


def repair_quotes(
    draft: DraftPulse,
    reviews_by_id: Mapping[str, SanitizedReview],
    errors: Sequence[VerificationError],
    llm_client: LLMClient,
) -> DraftPulse:
    """Re-prompt only for offending quote slots while preserving verified quotes."""
    failing_indices = _identify_failing_quote_indices(draft.quotes, reviews_by_id)
    if not failing_indices:
        return draft

    kept_ids = {
        quote.review_id
        for idx, quote in enumerate(draft.quotes)
        if idx not in failing_indices
    }
    candidates = collect_quote_candidates(
        draft.top_themes,
        reviews_by_id,
        per_theme_limit=15,
        exclude_ids=kept_ids,
    )
    failing_details = [
        {"slot": idx, "bad_review_id": draft.quotes[idx].review_id}
        for idx in failing_indices
    ]
    error_messages = [e.detail for e in errors if e.code == "NON_VERBATIM_QUOTE"]

    system_prompt = (
        f"Replace ONLY the {len(failing_indices)} invalid quote(s) with exact contiguous "
        "verbatim substrings (>= 4 words and <= 20 words) copied character-for-character from "
        "candidate `text`. Do NOT reuse any `review_id` in `already_used_review_ids`, and return "
        f"exactly {len(failing_indices)} replacement item(s) in `quotes`."
    )
    user_prompt = (
        f"Verification failures: {json.dumps(error_messages, ensure_ascii=False)}\n"
        f"Already used valid review_ids (do not reuse): {sorted(kept_ids)}\n"
        f"Slots to replace: {json.dumps(failing_details, ensure_ascii=False)}\n"
        f"Candidate reviews:\n{json.dumps(candidates, ensure_ascii=False)}"
    )

    response = llm_client.complete_json(system_prompt, user_prompt, QuoteReplacementResponse)
    replacement_candidates = [
        sel for sel in response.quotes if sel.review_id not in kept_ids
    ] or list(response.quotes)

    new_quotes = list(draft.quotes)
    for slot_pos, draft_idx in enumerate(failing_indices):
        if slot_pos < len(replacement_candidates):
            converted = _to_quote_candidates([replacement_candidates[slot_pos]], reviews_by_id)[0]
            new_quotes[draft_idx] = converted

    return draft.model_copy(update={"quotes": new_quotes})


def compress_pulse(
    draft: DraftPulse,
    llm_client: LLMClient,
    settings: AppSettings,
) -> DraftPulse:
    """Compress theme summaries and action ideas while passing quotes as read-only immutable."""
    current_note = render_pulse_markdown(draft, product_name=settings.product.name)
    current_total_words = count_words(current_note)
    editable_words = sum(count_words(t.summary) for t in draft.top_themes) + sum(
        count_words(a.action) for a in draft.action_ideas
    )
    fixed_and_quote_words = current_total_words - editable_words
    editable_budget = max(18, settings.pipeline.max_words - fixed_and_quote_words - 10)

    readonly_quotes = [q.model_dump() for q in draft.quotes]
    current_summaries = [
        {"theme_id": t.theme_id, "label": t.label, "summary": t.summary}
        for t in draft.top_themes
    ]
    current_actions = [a.model_dump() for a in draft.action_ideas]

    system_prompt = (
        f"Compress ONLY `theme_summaries` and `action_ideas` so their combined word count is "
        f"at most {editable_budget} words (total rendered note is currently {current_total_words} "
        f"words and must be <= {settings.pipeline.max_words}). Preserve core facts and valid "
        "`theme_id`s. Do NOT modify or output `quotes`—quotes are read-only."
    )
    user_prompt = (
        f"Read-only immutable quotes (for context only, {sum(count_words(q.verbatim_text) for q in draft.quotes)} words):\n"
        f"{json.dumps(readonly_quotes, ensure_ascii=False)}\n\n"
        f"Current theme summaries to tighten:\n{json.dumps(current_summaries, ensure_ascii=False)}\n\n"
        f"Current action ideas to tighten:\n{json.dumps(current_actions, ensure_ascii=False)}"
    )

    compressed = llm_client.complete_json(system_prompt, user_prompt, CompressionResponse)
    updated_all, updated_top = _apply_theme_summaries(
        draft.all_themes, draft.top_themes, compressed.theme_summaries
    )
    return draft.model_copy(
        update={
            "all_themes": updated_all,
            "top_themes": updated_top,
            "action_ideas": list(compressed.action_ideas),
        }
    )
