"""File export loaders for public Google Play and Apple App Store review dumps."""

from __future__ import annotations

import csv
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from src.ingest.normalize import IngestionStats, normalize_records
from src.models import SanitizedReview, StoreType


def _extract_json_rows(payload: Any, path: Path) -> list[Mapping[str, Any]]:
    if isinstance(payload, list):
        return [row for row in payload if isinstance(row, Mapping)]
    if isinstance(payload, Mapping):
        for key in ("reviews", "data", "items"):
            candidate = payload.get(key)
            if isinstance(candidate, list):
                return [row for row in candidate if isinstance(row, Mapping)]
    raise ValueError(f"Unsupported JSON review export structure in {path}")


def _load_csv_rows(path: Path) -> list[dict[str, Any]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            return []
        clean_headers = [name.lstrip("\ufeff").strip() if name else "" for name in reader.fieldnames]
        rows: list[dict[str, Any]] = []
        for raw_row in reader:
            cleaned: dict[str, Any] = {}
            for orig_key, clean_key in zip(reader.fieldnames, clean_headers, strict=False):
                if clean_key:
                    cleaned[clean_key] = raw_row.get(orig_key)
            rows.append(cleaned)
        return rows


def load_from_path(
    path: Path,
    default_store: StoreType | None = None,
) -> tuple[list[SanitizedReview], IngestionStats]:
    """Load and normalize reviews from a .json or .csv export file."""
    suffix = path.suffix.lower()
    if suffix == ".json":
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
        rows = _extract_json_rows(payload, path)
    elif suffix == ".csv":
        rows = _load_csv_rows(path)
    else:
        raise ValueError(f"Unsupported export format '{path.suffix}' for {path}; expected .json or .csv")

    return normalize_records(rows, default_store=default_store)


def load_from_paths(
    paths: Sequence[Path],
    default_store: StoreType | None = None,
) -> tuple[list[SanitizedReview], IngestionStats]:
    """Load and combine reviews from multiple export files."""
    combined_reviews: list[SanitizedReview] = []
    combined_stats = IngestionStats()
    for path in paths:
        reviews, stats = load_from_path(path, default_store=default_store)
        combined_reviews.extend(reviews)
        combined_stats.total_rows += stats.total_rows
        combined_stats.accepted_rows += stats.accepted_rows
        combined_stats.dropped_malformed += stats.dropped_malformed
        combined_stats.partial_fetch = combined_stats.partial_fetch or stats.partial_fetch
        combined_stats.warnings.extend(stats.warnings)
    return combined_reviews, combined_stats
