"""Canonical Markdown renderer and strict whitespace word counter for weekly pulses."""

from __future__ import annotations

import re

from src.models import DraftPulse, StoreType, VerifiedPulse

_STORE_LABELS: dict[StoreType, str] = {
    "play_store": "Play Store",
    "app_store": "App Store",
}

_WORD_TOKEN_RE = re.compile(r"\S+")


def _clean_inline(text: str) -> str:
    return " ".join(text.split())


def count_words(text: str) -> int:
    """Count whitespace-delimited tokens including Markdown syntax (strictest bound)."""
    return len(_WORD_TOKEN_RE.findall(text))


def render_pulse_markdown(
    pulse: DraftPulse | VerifiedPulse,
    product_name: str = "Groww",
) -> str:
    """Render a DraftPulse or VerifiedPulse into the canonical <=250-word Markdown note."""
    theme_heading = f"## Top {len(pulse.top_themes)} Themes"
    lines: list[str] = [
        f"# {product_name} Weekly Review Pulse ({pulse.window_start.isoformat()} to {pulse.window_end.isoformat()})",
        f"**Sample:** {pulse.total_reviews_analyzed} reviews · **Avg:** {pulse.avg_rating:.1f}★",
        "",
        theme_heading,
    ]

    for idx, theme in enumerate(pulse.top_themes, start=1):
        label = _clean_inline(theme.label)
        summary = _clean_inline(theme.summary)
        lines.append(
            f"{idx}. **{label}** ({theme.review_count}, {theme.share_pct:.0f}%, "
            f"{theme.avg_rating:.1f}★): {summary}"
        )

    lines.extend(["", "## User Voices"])
    for quote in pulse.quotes:
        store_label = _STORE_LABELS[quote.store]
        verbatim = _clean_inline(quote.verbatim_text)
        lines.append(f'- "{verbatim}" — *{store_label}, {quote.rating}★*')

    lines.extend(["", "## Next Actions"])
    for action in pulse.action_ideas:
        action_text = _clean_inline(action.action)
        lines.append(f"- **[{action.audience}]** {action_text}")

    return "\n".join(lines)


def _share_bar(share_pct: float, width: int = 12) -> str:
    clamped = max(0.0, min(100.0, share_pct))
    filled = round((clamped / 100.0) * width)
    if clamped > 0 and filled == 0:
        filled = 1
    return ("█" * filled) + ("░" * (width - filled))


def render_google_doc_pulse(
    pulse: VerifiedPulse,
    product_name: str = "Groww",
) -> str:
    """Render a structured, aligned report with tables and bar charts for plain-text Docs MCP."""
    title = f"{product_name.upper()} WEEKLY REVIEW PULSE"
    meta = (
        f"Window: {pulse.window_start.isoformat()} to {pulse.window_end.isoformat()}   |   "
        f"Reviews: {pulse.total_reviews_analyzed}   |   Avg Rating: {pulse.avg_rating:.1f}★"
    )
    divider = "─" * 72
    heavy_divider = "═" * 72

    label_width = max(
        [len("Theme")] + [len(_clean_inline(t.label)) + 3 for t in pulse.top_themes]
    )

    lines: list[str] = [
        title,
        meta,
        heavy_divider,
        "",
        f"TOP {len(pulse.top_themes)} THEMES & VOLUME CHART",
        divider,
        f"{'Theme':<{label_width}} | {'Count':>5} | {'Share':>5} | {'Avg':>4} | Volume Graph",
        divider,
    ]

    for idx, theme in enumerate(pulse.top_themes, start=1):
        numbered_label = f"{idx}. {_clean_inline(theme.label)}"
        bar = _share_bar(theme.share_pct)
        lines.append(
            f"{numbered_label:<{label_width}} | {theme.review_count:>5} | "
            f"{theme.share_pct:>4.0f}% | {theme.avg_rating:>3.1f}★ | {bar}"
        )

    lines.extend([divider, "", "THEME SUMMARIES"])
    for idx, theme in enumerate(pulse.top_themes, start=1):
        lines.append(f"  {idx}. {_clean_inline(theme.label)}: {_clean_inline(theme.summary)}")

    lines.extend(["", "USER VOICES (VERBATIM)", divider])
    for quote in pulse.quotes:
        store_label = _STORE_LABELS[quote.store]
        lines.append(f'  • "{_clean_inline(quote.verbatim_text)}"')
        lines.append(f"    — {store_label}, {quote.rating}★")
        lines.append("")

    audience_width = max(
        [len("Team")] + [len(a.audience) for a in pulse.action_ideas]
    )
    lines.extend([
        "NEXT ACTIONS",
        divider,
        f"  {'Team':<{audience_width}} | Action",
        f"  {'-' * audience_width}-+-{'-' * 54}",
    ])
    for action in pulse.action_ideas:
        lines.append(f"  {action.audience:<{audience_width}} | {_clean_inline(action.action)}")

    return "\n".join(lines)
