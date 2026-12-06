"""Allowlist normalization and early identity-field stripping for raw reviews."""

from __future__ import annotations

import datetime as dt
import hashlib
from collections.abc import Iterable, Mapping
from typing import Any

from pydantic import BaseModel, Field

from src.models import SanitizedReview, StoreType

IST = dt.timezone(dt.timedelta(hours=5, minutes=30), name="IST")

_STORE_ALIASES: dict[str, StoreType] = {
    "play_store": "play_store",
    "playstore": "play_store",
    "google_play": "play_store",
    "googleplay": "play_store",
    "play": "play_store",
    "android": "play_store",
    "app_store": "app_store",
    "appstore": "app_store",
    "apple": "app_store",
    "ios": "app_store",
}

_DATE_FORMATS: tuple[str, ...] = (
    "%Y-%m-%d",
    "%Y-%m-%d %H:%M:%S",
    "%Y/%m/%d",
    "%d/%m/%Y",
    "%d-%m-%Y",
    "%b %d, %Y",
    "%B %d, %Y",
    "%b %d, %Y, %I:%M:%S %p",
    "%b %d, %Y %I:%M:%S %p",
)


class IngestionStats(BaseModel):
    """Audit metrics collected while parsing or fetching reviews."""

    total_rows: int = 0
    accepted_rows: int = 0
    dropped_malformed: int = 0
    partial_fetch: bool = False
    warnings: list[str] = Field(default_factory=list)


def compute_review_id(store: StoreType, review_date: dt.date, title: str, text: str) -> str:
    """Compute a deterministic 16-char hash from non-identifying review fields."""
    payload = f"{store}|{review_date.isoformat()}|{title.strip()}|{text.strip()}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _pick_first(raw: Mapping[str, Any], keys: tuple[str, ...]) -> Any:
    lowered = {str(k).strip().lower(): v for k, v in raw.items()}
    for key in keys:
        if key in raw and raw[key] is not None:
            return raw[key]
        if key.lower() in lowered and lowered[key.lower()] is not None:
            return lowered[key.lower()]
    return None


def _normalize_store(value: Any, default_store: StoreType | None) -> StoreType | None:
    if value is None or str(value).strip() == "":
        return default_store
    normalized = str(value).strip().lower().replace("-", "_").replace(" ", "_")
    return _STORE_ALIASES.get(normalized)


def _normalize_rating(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        numeric = float(str(value).strip())
    except ValueError:
        return None
    if not numeric.is_integer():
        return None
    rating = int(numeric)
    return rating if 1 <= rating <= 5 else None


def _normalize_date(value: Any) -> dt.date | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, dt.datetime):
        aware = value if value.tzinfo is not None else value.replace(tzinfo=IST)
        return aware.astimezone(IST).date()
    if isinstance(value, dt.date):
        return value
    if isinstance(value, (int, float)):
        seconds = float(value) / 1000.0 if abs(float(value)) > 1e11 else float(value)
        try:
            return dt.datetime.fromtimestamp(seconds, tz=dt.UTC).astimezone(IST).date()
        except (OverflowError, OSError, ValueError):
            return None

    text = str(value).strip()
    if not text:
        return None

    # Numeric epoch passed as string
    if text.isdigit():
        return _normalize_date(int(text))

    # ISO-8601 strings (including trailing Z)
    iso_candidate = f"{text[:-1]}+00:00" if text.endswith("Z") else text
    try:
        parsed_dt = dt.datetime.fromisoformat(iso_candidate)
        if "T" in text or " " in text or parsed_dt.tzinfo is not None:
            aware = parsed_dt if parsed_dt.tzinfo is not None else parsed_dt.replace(tzinfo=IST)
            return aware.astimezone(IST).date()
        return parsed_dt.date()
    except ValueError:
        pass

    for fmt in _DATE_FORMATS:
        try:
            parsed = dt.datetime.strptime(text, fmt)
            return parsed.date()
        except ValueError:
            continue
    return None


def _clean_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def normalize_record(
    raw: Mapping[str, Any],
    default_store: StoreType | None = None,
) -> SanitizedReview | None:
    """Convert a raw export row into a SanitizedReview using a strict field allowlist.

    Any reviewer identity fields (e.g., userName, author, device, reviewId) are
    never read or copied.
    """
    store = _normalize_store(
        _pick_first(raw, ("store", "source", "platform")),
        default_store=default_store,
    )
    rating = _normalize_rating(
        _pick_first(raw, ("rating", "score", "star rating", "stars", "ratingvalue"))
    )
    review_date = _normalize_date(
        _pick_first(
            raw,
            (
                "date",
                "at",
                "updated",
                "timestamp",
                "review submit date",
                "review submit date and time",
                "submitted_at",
            ),
        )
    )
    if store is None or rating is None or review_date is None:
        return None

    title = _clean_text(
        _pick_first(raw, ("title", "review title", "reviewtitle", "subject"))
    )
    text = _clean_text(
        _pick_first(
            raw,
            ("text", "content", "body", "review text", "review_text", "comment"),
        )
    )

    review_id = compute_review_id(store=store, review_date=review_date, title=title, text=text)
    return SanitizedReview(
        review_id=review_id,
        store=store,
        rating=rating,  # type: ignore[arg-type]
        title=title,
        text=text,
        date=review_date,
    )


def normalize_records(
    rows: Iterable[Mapping[str, Any]],
    default_store: StoreType | None = None,
) -> tuple[list[SanitizedReview], IngestionStats]:
    """Normalize an iterable of raw review mappings and collect ingestion stats."""
    stats = IngestionStats()
    reviews: list[SanitizedReview] = []
    for row in rows:
        stats.total_rows += 1
        if not isinstance(row, Mapping):
            stats.dropped_malformed += 1
            continue
        normalized = normalize_record(row, default_store=default_store)
        if normalized is None:
            stats.dropped_malformed += 1
            continue
        reviews.append(normalized)
        stats.accepted_rows += 1
    return reviews, stats
