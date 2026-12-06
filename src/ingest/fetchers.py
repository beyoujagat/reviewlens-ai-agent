"""Unauthenticated public store review fetchers and stripped snapshot caching."""

from __future__ import annotations

import datetime as dt
import json
import random
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import httpx

from src.ingest.normalize import IngestionStats, normalize_record
from src.models import SanitizedReview
from src.sanitize.pii import scrub_review

_RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}


class PublicFetchError(RuntimeError):
    """Raised when public feed fetching fails or hits unrecoverable rate limits."""


def _rss_label(node: Any) -> str:
    if isinstance(node, dict):
        label = node.get("label")
        return str(label) if label is not None else ""
    return ""


def _parse_app_store_entries(payload: dict[str, Any]) -> list[dict[str, Any]]:
    feed = payload.get("feed")
    if not isinstance(feed, dict):
        return []
    raw_entries = feed.get("entry")
    if isinstance(raw_entries, dict):
        entries = [raw_entries]
    elif isinstance(raw_entries, list):
        entries = [item for item in raw_entries if isinstance(item, dict)]
    else:
        return []

    parsed: list[dict[str, Any]] = []
    for entry in entries:
        # Apple's first RSS entry is app metadata and lacks im:rating.
        if "im:rating" not in entry:
            continue
        parsed.append(
            {
                "store": "app_store",
                "rating": _rss_label(entry.get("im:rating")),
                "title": _rss_label(entry.get("title")),
                "text": _rss_label(entry.get("content")),
                "date": _rss_label(entry.get("updated")),
            }
        )
    return parsed


def _get_with_backoff(
    client: httpx.Client,
    url: str,
    max_retries: int,
    base_delay: float,
    sleep_fn: Callable[[float], None],
) -> httpx.Response:
    last_exc: Exception | None = None
    for attempt in range(max_retries + 1):
        try:
            response = client.get(url)
            if response.status_code not in _RETRYABLE_STATUS_CODES:
                response.raise_for_status()
                return response
            last_exc = httpx.HTTPStatusError(
                f"HTTP {response.status_code} from {url}",
                request=response.request,
                response=response,
            )
        except httpx.HTTPError as exc:
            last_exc = exc

        if attempt < max_retries:
            sleep_fn(base_delay * (2**attempt))

    raise PublicFetchError(f"Failed to fetch public feed {url}: {last_exc}") from last_exc


def fetch_app_store_rss(
    app_id: str,
    country: str = "in",
    cutoff_date: dt.date | None = None,
    max_pages: int = 10,
    client: httpx.Client | None = None,
    allow_partial: bool = False,
    max_retries: int = 2,
    base_delay: float = 1.0,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> tuple[list[SanitizedReview], IngestionStats]:
    """Fetch public App Store reviews via Apple's unauthenticated RSS JSON feed."""
    stats = IngestionStats()
    reviews: list[SanitizedReview] = []
    owns_client = client is None
    http_client = client or httpx.Client(timeout=15.0)

    try:
        for page in range(1, max_pages + 1):
            url = (
                f"https://itunes.apple.com/{country}/rss/customerreviews/"
                f"page={page}/id={app_id}/sortby=mostrecent/json"
            )
            try:
                response = _get_with_backoff(
                    http_client, url, max_retries=max_retries, base_delay=base_delay, sleep_fn=sleep_fn
                )
                payload = response.json()
            except (PublicFetchError, ValueError) as exc:
                if allow_partial and reviews:
                    stats.partial_fetch = True
                    stats.warnings.append(f"App Store RSS stopped at page {page}: {exc}")
                    break
                raise PublicFetchError(f"App Store RSS fetch aborted at page {page}: {exc}") from exc

            entries = _parse_app_store_entries(payload)
            if not entries:
                break

            all_older_than_cutoff = cutoff_date is not None
            for raw_row in entries:
                stats.total_rows += 1
                normalized = normalize_record(raw_row, default_store="app_store")
                if normalized is None:
                    stats.dropped_malformed += 1
                    continue
                if cutoff_date is None or normalized.date >= cutoff_date:
                    all_older_than_cutoff = False
                reviews.append(normalized)
                stats.accepted_rows += 1

            if all_older_than_cutoff:
                break
    finally:
        if owns_client:
            http_client.close()

    return reviews, stats


def fetch_play_store_public(
    package_id: str,
    lang: str = "en",
    country: str = "in",
    cutoff_date: dt.date | None = None,
    max_pages: int = 10,
    batch_count: int = 100,
    allow_partial: bool = False,
    scraper_fn: Callable[..., tuple[list[dict[str, Any]], Any]] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> tuple[list[SanitizedReview], IngestionStats]:
    """Fetch public Play Store reviews via google-play-scraper without store login."""
    if scraper_fn is None:
        from google_play_scraper import Sort
        from google_play_scraper import reviews as gplay_reviews

        def _default_scraper(**kwargs: Any) -> tuple[list[dict[str, Any]], Any]:
            return gplay_reviews(sort=Sort.NEWEST, **kwargs)

        active_scraper = _default_scraper
    else:
        active_scraper = scraper_fn

    stats = IngestionStats()
    collected: list[SanitizedReview] = []
    continuation_token: Any = None

    for page in range(1, max_pages + 1):
        try:
            raw_batch, continuation_token = active_scraper(
                app_id=package_id,
                lang=lang,
                country=country,
                count=batch_count,
                continuation_token=continuation_token,
            )
        except Exception as exc:
            if allow_partial and collected:
                stats.partial_fetch = True
                stats.warnings.append(f"Play Store public fetch stopped at page {page}: {exc}")
                break
            raise PublicFetchError(f"Play Store public fetch aborted at page {page}: {exc}") from exc

        if not raw_batch:
            break

        all_older_than_cutoff = cutoff_date is not None
        for raw_row in raw_batch:
            stats.total_rows += 1
            normalized = normalize_record(raw_row, default_store="play_store")
            if normalized is None:
                stats.dropped_malformed += 1
                continue
            if cutoff_date is None or normalized.date >= cutoff_date:
                all_older_than_cutoff = False
            collected.append(normalized)
            stats.accepted_rows += 1

        if all_older_than_cutoff or continuation_token is None:
            break

        sleep_fn(random.uniform(0.5, 1.0))

    return collected, stats


def save_public_snapshot(
    reviews: Sequence[SanitizedReview],
    cache_dir: Path,
    snapshot_date: dt.date,
) -> Path:
    """Persist PII-scrubbed SanitizedReview records to artifacts/cache/<date>_public_export.json."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    out_path = cache_dir / f"{snapshot_date.isoformat()}_public_export.json"
    scrubbed = [scrub_review(review)[0] for review in reviews]
    serialized = [review.model_dump(mode="json") for review in scrubbed]
    out_path.write_text(json.dumps(serialized, indent=2, ensure_ascii=False), encoding="utf-8")
    return out_path
