"""Deterministic fintech PII scrubber and detector for review titles and bodies."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

from src.models import SanitizedReview

PII_PLACEHOLDERS: tuple[str, ...] = (
    "[URL]",
    "[EMAIL]",
    "[UPI_ID]",
    "[ID]",
    "[PHONE]",
    "[HANDLE]",
)

_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_UPI_ID_RE = re.compile(r"\b[A-Za-z0-9._-]{2,}@[A-Za-z]{2,}\b")
_PAN_RE = re.compile(r"\b[A-Za-z]{5}[0-9]{4}[A-Za-z]\b")
_INDIAN_PHONE_RE = re.compile(
    r"(?<![\d.])(?:\+?91[\-\s]?|0)?[6-9](?:\d{9}|\d{4}[\-\s]\d{5})\b"
)
_INTL_PHONE_RE = re.compile(r"(?<![\d.])\+\d{1,3}[\-\s](?:\d[\-\s]?){7,12}\d\b")
_NUMERIC_ID_RE = re.compile(r"\b\d(?:[\d\s\-]{6,})\d\b")
_HANDLE_RE = re.compile(r"(?<![A-Za-z0-9._%+-])@[A-Za-z0-9_]{2,}\b")

_CURRENCY_PREFIX_RE = re.compile(r"(?:₹|rs\.?|inr)\s*$", re.IGNORECASE)
_FY_YEAR_PAIR_RE = re.compile(r"^(?:19|20)\d{2}[\-\s](?:19|20)\d{2}$")
_ISO_OR_DMY_DATE_RE = re.compile(
    r"^(?:\d{4}[\-\s]\d{2}[\-\s]\d{2}|\d{2}[\-\s]\d{2}[\-\s]\d{4})$"
)


@dataclass(frozen=True)
class _PiiRule:
    name: str
    scrub_fn: Callable[[str], tuple[str, bool]]


def _make_regex_scrubber(pattern: re.Pattern[str], replacement: str) -> Callable[[str], tuple[str, bool]]:
    def _apply(text: str) -> tuple[str, bool]:
        cleaned, count = pattern.subn(replacement, text)
        return cleaned, count > 0

    return _apply


def _is_currency_prefixed(text: str, start: int) -> bool:
    prefix = text[max(0, start - 8) : start]
    return bool(_CURRENCY_PREFIX_RE.search(prefix))


def _is_valid_numeric_id_match(text: str, match: re.Match[str]) -> bool:
    candidate = match.group(0)
    if _is_currency_prefixed(text, match.start()):
        return False
    # Ignore financial years (2025-2026) and numeric dates (2026-11-14 / 14-11-2026)
    if _FY_YEAR_PAIR_RE.match(candidate) or _ISO_OR_DMY_DATE_RE.match(candidate):
        return False
    # Avoid joining separate numbers across multi-space orspaced-hyphen ranges ("2026 - 2027")
    if " - " in candidate or "  " in candidate:
        return False
    digit_count = sum(ch.isdigit() for ch in candidate)
    return digit_count >= 8


def _scrub_phones(text: str) -> tuple[str, bool]:
    matched = False

    def _replace_indian(match: re.Match[str]) -> str:
        nonlocal matched
        if _is_currency_prefixed(text, match.start()):
            return match.group(0)
        matched = True
        return "[PHONE]"

    cleaned = _INDIAN_PHONE_RE.sub(_replace_indian, text)

    def _replace_intl(match: re.Match[str]) -> str:
        nonlocal matched
        matched = True
        return "[PHONE]"

    cleaned = _INTL_PHONE_RE.sub(_replace_intl, cleaned)
    return cleaned, matched


def _scrub_numeric_ids(text: str) -> tuple[str, bool]:
    matched = False

    def _replace(match: re.Match[str]) -> str:
        nonlocal matched
        if not _is_valid_numeric_id_match(text, match):
            return match.group(0)
        matched = True
        return "[ID]"

    cleaned = _NUMERIC_ID_RE.sub(_replace, text)
    return cleaned, matched


# Order matters to avoid partial overlaps (e.g., URLs before handles/IDs, emails before UPI IDs).
_PII_RULES: tuple[_PiiRule, ...] = (
    _PiiRule("URL", _make_regex_scrubber(_URL_RE, "[URL]")),
    _PiiRule("EMAIL", _make_regex_scrubber(_EMAIL_RE, "[EMAIL]")),
    _PiiRule("UPI_ID", _make_regex_scrubber(_UPI_ID_RE, "[UPI_ID]")),
    _PiiRule("PAN", _make_regex_scrubber(_PAN_RE, "[ID]")),
    _PiiRule("PHONE", _scrub_phones),
    _PiiRule("ID", _scrub_numeric_ids),
    _PiiRule("HANDLE", _make_regex_scrubber(_HANDLE_RE, "[HANDLE]")),
)


def scrub_pii(text: str) -> tuple[str, list[str]]:
    """Redact fintech and personal PII from text in deterministic rule order.

    Returns ``(cleaned_text, matched_rule_names)`` for audit logging.
    """
    if not text:
        return text, []

    current = text
    matched_rules: list[str] = []
    for rule in _PII_RULES:
        current, matched = rule.scrub_fn(current)
        if matched:
            matched_rules.append(rule.name)
    return current, matched_rules


def contains_pii(text: str) -> list[str]:
    """Return ordered PII rule names detected in ``text`` without mutating it."""
    _, matched_rules = scrub_pii(text)
    return matched_rules


def contains_redaction_placeholder(text: str) -> bool:
    """Return True if ``text`` contains any deterministic redaction placeholder."""
    return any(placeholder in text for placeholder in PII_PLACEHOLDERS)


def scrub_review(review: SanitizedReview) -> tuple[SanitizedReview, list[str]]:
    """Scrub PII from both ``review.title`` and ``review.text``."""
    clean_title, title_hits = scrub_pii(review.title)
    clean_text, text_hits = scrub_pii(review.text)

    combined_hits: list[str] = []
    for hit in [*title_hits, *text_hits]:
        if hit not in combined_hits:
            combined_hits.append(hit)

    if not combined_hits:
        return review, []

    return review.model_copy(update={"title": clean_title, "text": clean_text}), combined_hits
