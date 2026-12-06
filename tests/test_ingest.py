"""Tests for Phase 1 review ingestion, allowlist stripping, and public fetchers."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from src.ingest import (
    PublicFetchError,
    fetch_app_store_rss,
    fetch_play_store_public,
    load_from_path,
    load_from_paths,
    normalize_record,
    save_public_snapshot,
)

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
ALLOWED_KEYS = {"review_id", "store", "rating", "title", "text", "date"}


def test_load_sample_reviews_json_strips_identity_fields() -> None:
    reviews, stats = load_from_path(FIXTURES_DIR / "sample_reviews.json")
    assert stats.total_rows == 52
    assert stats.accepted_rows == 52
    assert stats.dropped_malformed == 0

    for review in reviews:
        assert set(review.model_dump().keys()) == ALLOWED_KEYS
    # First fixture row has null title and userName/device/reviewId
    assert reviews[0].title == ""
    assert "userName" not in reviews[0].model_dump()


def test_load_sample_play_console_csv_bom_and_dates() -> None:
    reviews, stats = load_from_path(
        FIXTURES_DIR / "sample_play_console.csv",
        default_store="play_store",
    )
    assert stats.total_rows == 10
    assert stats.accepted_rows == 10
    assert reviews[0].date == dt.date(2026, 11, 14)
    assert reviews[0].title == ""
    assert "👍" in reviews[1].text
    assert reviews[9].text == ""
    for review in reviews:
        assert set(review.model_dump().keys()) == ALLOWED_KEYS


def test_csv_and_json_normalize_identically(tmp_path: Path) -> None:
    json_path = tmp_path / "one.json"
    json_path.write_text(
        json.dumps(
            [
                {
                    "store": "play_store",
                    "rating": 2,
                    "title": None,
                    "text": "Charts freeze at 9:15 AM market open almost every expiry day",
                    "date": "2026-11-24",
                    "userName": "Hidden Person",
                }
            ]
        ),
        encoding="utf-8",
    )
    csv_path = tmp_path / "one.csv"
    csv_path.write_text(
        "\ufeffReview Submit Date,Star Rating,Review Title,Review Text,userName\n"
        '"Nov 24, 2026",2,,"Charts freeze at 9:15 AM market open almost every expiry day",Hidden Person\n',
        encoding="utf-8",
    )

    json_reviews, _ = load_from_path(json_path)
    csv_reviews, _ = load_from_path(csv_path, default_store="play_store")
    assert json_reviews[0] == csv_reviews[0]


def test_date_timezone_conversion_and_malformed_drops() -> None:
    # 20:00 UTC on Nov 14 is 01:30 IST on Nov 15
    rec = normalize_record(
        {
            "store": "app_store",
            "rating": "5",
            "title": "Fast",
            "text": "Great mutual fund tracking",
            "date": "2026-11-14T20:00:00Z",
        }
    )
    assert rec is not None
    assert rec.date == dt.date(2026, 11, 15)

    # Epoch ms for 2026-11-14T00:00:00Z -> 2026-11-14 05:30 IST
    epoch_ms = int(dt.datetime(2026, 11, 14, 0, 0, tzinfo=dt.UTC).timestamp() * 1000)
    rec_epoch = normalize_record(
        {
            "store": "play_store",
            "rating": 4,
            "text": "Smooth SIP setup",
            "date": epoch_ms,
        }
    )
    assert rec_epoch is not None
    assert rec_epoch.date == dt.date(2026, 11, 14)

    assert normalize_record({"store": "play_store", "rating": 6, "text": "x", "date": "2026-11-14"}) is None
    assert normalize_record({"store": "play_store", "rating": 4, "text": "x", "date": "not-a-date"}) is None
    assert normalize_record({"rating": 4, "text": "x", "date": "2026-11-14"}) is None


def test_load_from_paths_combines_stats() -> None:
    reviews, stats = load_from_paths(
        [FIXTURES_DIR / "sample_reviews.json", FIXTURES_DIR / "sample_play_console.csv"],
        default_store="play_store",
    )
    assert len(reviews) == 62
    assert stats.total_rows == 62
    assert stats.accepted_rows == 62


def test_fetch_app_store_rss_backoff_and_cutoff() -> None:
    attempts = {"page1": 0}
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if "page=1" in str(request.url):
            attempts["page1"] += 1
            if attempts["page1"] == 1:
                return httpx.Response(429, json={"error": "rate limit"})
            return httpx.Response(
                200,
                json={
                    "feed": {
                        "entry": [
                            {"im:name": {"label": "Groww"}},  # metadata entry without im:rating
                            {
                                "author": {"name": {"label": "Secret User"}},
                                "im:rating": {"label": "5"},
                                "title": {"label": "Nice app"},
                                "content": {"label": "Easy mutual fund investing"},
                                "updated": {"label": "2026-12-01T10:00:00Z"},
                            },
                        ]
                    }
                },
            )
        return httpx.Response(
            200,
            json={
                "feed": {
                    "entry": {
                        "author": {"name": {"label": "Old User"}},
                        "im:rating": {"label": "2"},
                        "title": {"label": "Old bug"},
                        "content": {"label": "Old review before cutoff"},
                        "updated": {"label": "2026-08-01T10:00:00Z"},
                    }
                }
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    reviews, stats = fetch_app_store_rss(
        app_id="1404871703",
        cutoff_date=dt.date(2026, 9, 12),
        max_pages=5,
        client=client,
        base_delay=0.25,
        sleep_fn=sleeps.append,
    )
    assert sleeps == [0.25]
    assert len(reviews) == 2
    assert stats.accepted_rows == 2
    assert set(reviews[0].model_dump().keys()) == ALLOWED_KEYS


def test_fetch_app_store_rss_rate_limit_partial_vs_abort() -> None:
    call_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_count
        call_count += 1
        if "page=1" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "feed": {
                        "entry": [
                            {
                                "im:rating": {"label": "4"},
                                "title": {"label": "Good"},
                                "content": {"label": "Quick SIP creation"},
                                "updated": {"label": "2026-12-02T10:00:00Z"},
                            }
                        ]
                    }
                },
            )
        return httpx.Response(503, text="Service Unavailable")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(PublicFetchError):
        fetch_app_store_rss(
            app_id="1404871703",
            max_pages=3,
            client=client,
            allow_partial=False,
            max_retries=1,
            sleep_fn=lambda _: None,
        )

    reviews, stats = fetch_app_store_rss(
        app_id="1404871703",
        max_pages=3,
        client=client,
        allow_partial=True,
        max_retries=1,
        sleep_fn=lambda _: None,
    )
    assert len(reviews) == 1
    assert stats.partial_fetch is True
    assert len(stats.warnings) == 1


def test_fetch_play_store_public_and_snapshot(tmp_path: Path) -> None:
    pages: list[tuple[list[dict[str, Any]], str | None]] = [
        (
            [
                {
                    "reviewId": "gp:1",
                    "userName": "Private Name",
                    "content": "UPI autopay failed during SIP",
                    "score": 1,
                    "at": dt.datetime(2026, 12, 2, 11, 0),
                }
            ],
            "tok_2",
        ),
        (
            [
                {
                    "reviewId": "gp:2",
                    "userName": "Private Name 2",
                    "content": "Old review before cutoff",
                    "score": 3,
                    "at": dt.datetime(2026, 8, 15, 11, 0),
                }
            ],
            "tok_3",
        ),
    ]
    idx = {"i": 0}

    def fake_scraper(**_: Any) -> tuple[list[dict[str, Any]], str | None]:
        res = pages[idx["i"]]
        idx["i"] += 1
        return res

    reviews, stats = fetch_play_store_public(
        package_id="com.nextbillion.groww",
        cutoff_date=dt.date(2026, 9, 12),
        max_pages=5,
        scraper_fn=fake_scraper,
        sleep_fn=lambda _: None,
    )
    assert len(reviews) == 2
    assert stats.accepted_rows == 2
    assert set(reviews[0].model_dump().keys()) == ALLOWED_KEYS

    snapshot_path = save_public_snapshot(reviews, tmp_path / "cache", dt.date(2026, 12, 5))
    assert snapshot_path.name == "2026-12-05_public_export.json"
    reloaded, _ = load_from_path(snapshot_path)
    assert reloaded == reviews
