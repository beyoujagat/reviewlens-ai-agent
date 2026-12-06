"""Tests for Phase 4 3-pass LLM clustering, deterministic ranking, and verify-and-repair loop."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import BaseModel

from src.analyze import (
    ClassificationBatchResponse,
    CompressionResponse,
    DraftPulseContent,
    DraftQuoteSelection,
    LLMClientError,
    MockLLMClient,
    PipelineVerificationError,
    QuoteReplacementResponse,
    TaxonomyResponse,
    ThemeSynthesisItem,
    aggregate_themes,
    analyze_from_raw,
    build_llm_client,
    build_stratified_sample,
    classify_reviews,
    run_analysis,
)
from src.config import AppSettings, DeliverySettings, LLMSettings
from src.ingest import compute_review_id, load_from_path
from src.models import (
    ActionIdea,
    ReviewClassification,
    SanitizedReview,
    ThemeDefinition,
)
from src.sanitize import InsufficientDataError, contains_pii

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"

_GROWW_THEMES = [
    ThemeDefinition(
        theme_id="onboarding_kyc",
        label="Onboarding & KYC",
        description="Account opening, video KYC, DigiLocker, PAN/Aadhaar eSign, and activation.",
    ),
    ThemeDefinition(
        theme_id="payments_upi",
        label="Payments & UPI",
        description="UPI autopay mandates, SIP debits, wallet deposits, and IPO mandates.",
    ),
    ThemeDefinition(
        theme_id="order_execution",
        label="Order Execution & Charts",
        description="Candlestick chart freezes, order latency, GTT, option chain, and stop-loss.",
    ),
    ThemeDefinition(
        theme_id="withdrawals_settlements",
        label="Withdrawals & Settlements",
        description="T+1 settlement locks, bank payouts, and mutual fund redemptions.",
    ),
    ThemeDefinition(
        theme_id="statements_app_ux",
        label="Statements & App UX",
        description="Capital gains PDFs, tax P&L reports, CAS import, and app stability.",
    ),
]


def _settings(batch_size: int = 20) -> AppSettings:
    return AppSettings(
        pipeline={"batch_size": batch_size},
        delivery=DeliverySettings(recipient_alias="me@example.com"),
    )


def _keyword_theme(title: str, text: str) -> str:
    combined = f"{title} {text}".lower()
    if any(k in combined for k in ("kyc", "onboarding", "demat", "penny drop", "nominee", "segment")):
        return "onboarding_kyc"
    if any(k in combined for k in ("upi", "autopay", "netbanking", "double debit", "wallet", "mandate")):
        return "payments_upi"
    if any(k in combined for k in ("chart", "candlestick", "order", "option chain", "gtt", "stop loss", "ipo apply")):
        return "order_execution"
    if any(k in combined for k in ("withdraw", "t+1", "payout", "redemption", "settlement")):
        return "withdrawals_settlements"
    return "statements_app_ux"


def _extract_json_block(prompt: str, marker: str) -> Any:
    idx = prompt.index(marker) + len(marker)
    return json.loads(prompt[idx:].strip())


def _build_happy_handler(
    *,
    paraphrase_first_quote: bool = False,
    bloat_first_draft: bool = False,
    always_paraphrase: bool = False,
):
    state = {"synthesis_calls": 0}

    def handler(_system: str, user_prompt: str, response_model: type[BaseModel]) -> BaseModel:
        if response_model is TaxonomyResponse:
            return TaxonomyResponse(themes=_GROWW_THEMES)

        if response_model is ClassificationBatchResponse:
            marker = "Reviews to classify"
            start = user_prompt.index(marker)
            json_start = user_prompt.index("[", start)
            rows = json.loads(user_prompt[json_start:])
            return ClassificationBatchResponse(
                classifications=[
                    ReviewClassification(
                        review_id=row["review_id"],
                        theme_id=_keyword_theme(row["title"], row["text"]),
                    )
                    for row in rows
                ]
            )

        if response_model is DraftPulseContent:
            state["synthesis_calls"] += 1
            candidates = _extract_json_block(user_prompt, "Representative candidate reviews:\n")
            picked: list[dict[str, Any]] = []
            seen_themes: set[str] = set()
            for cand in candidates:
                if cand["theme_id"] not in seen_themes:
                    seen_themes.add(cand["theme_id"])
                    picked.append(cand)
                if len(picked) == 3:
                    break
            for cand in candidates:
                if len(picked) == 3:
                    break
                if cand["review_id"] not in {p["review_id"] for p in picked}:
                    picked.append(cand)

            top_stats = json.loads(
                user_prompt.split("Top themes:\n")[1].split("\n\nRepresentative")[0]
            )

            summary_suffix = (
                " " + " ".join(["detail"] * 45)
                if bloat_first_draft
                else ""
            )
            summaries = [
                ThemeSynthesisItem(
                    theme_id=t["theme_id"],
                    summary=f"Users report recurring friction in {t['label'].lower()}.{summary_suffix}",
                )
                for t in top_stats
            ]

            quotes: list[DraftQuoteSelection] = []
            for idx, item in enumerate(picked):
                text = item["text"]
                if idx == 0 and (paraphrase_first_quote or always_paraphrase):
                    text = "This quote was paraphrased by the model and is not verbatim."
                quotes.append(DraftQuoteSelection(review_id=item["review_id"], verbatim_text=text))

            actions = [
                ActionIdea(
                    theme_id=top_stats[0]["theme_id"],
                    audience="Product/Growth",
                    action="Add instant status diagnostics and automated retry prompts for failed flows.",
                ),
                ActionIdea(
                    theme_id=top_stats[1 % len(top_stats)]["theme_id"],
                    audience="Support",
                    action="Update macro responses with real-time SLA timelines and clear next steps.",
                ),
                ActionIdea(
                    theme_id=top_stats[2 % len(top_stats)]["theme_id"],
                    audience="Leadership",
                    action="Prioritize peak-hour reliability targets across core onboarding and payment paths.",
                ),
            ]
            return DraftPulseContent(
                theme_summaries=summaries,
                quotes=quotes,
                action_ideas=actions,
            )

        if response_model is QuoteReplacementResponse:
            candidates = _extract_json_block(user_prompt, "Candidate reviews:\n")
            replacement_text = (
                "Another non verbatim paraphrased attempt that fails verification."
                if always_paraphrase
                else candidates[0]["text"]
            )
            return QuoteReplacementResponse(
                quotes=[
                    DraftQuoteSelection(
                        review_id=candidates[0]["review_id"],
                        verbatim_text=replacement_text,
                    )
                ]
            )

        if response_model is CompressionResponse:
            summaries_raw = json.loads(
                user_prompt.split("Current theme summaries to tighten:\n")[1].split(
                    "\n\nCurrent action ideas to tighten:"
                )[0]
            )
            actions_raw = json.loads(
                user_prompt.split("Current action ideas to tighten:\n")[1]
            )
            return CompressionResponse(
                theme_summaries=[
                    ThemeSynthesisItem(
                        theme_id=s["theme_id"],
                        summary=f"Frequent issues reported in {s['label'].lower()}.",
                    )
                    for s in summaries_raw
                ],
                action_ideas=[
                    ActionIdea(
                        theme_id=a["theme_id"],
                        audience=a["audience"],
                        action="Add clear status tracking and automated recovery.",
                    )
                    for a in actions_raw
                ],
            )

        raise AssertionError(f"Unexpected response_model: {response_model}")

    return handler


def test_happy_path_e2e_on_sample_reviews_fixture() -> None:
    raw_reviews, _ = load_from_path(FIXTURES_DIR / "sample_reviews.json")
    client = MockLLMClient(handler=_build_happy_handler())

    verified, filter_stats = analyze_from_raw(
        raw_reviews,
        client,
        _settings(batch_size=20),
        run_date=dt.date(2026, 12, 5),
        window_weeks=12,
    )

    assert filter_stats.retained_total == 44
    assert verified.total_reviews_analyzed == 44
    assert len(verified.all_themes) == 5
    assert sum(t.review_count for t in verified.all_themes) == 44
    assert len(verified.top_themes) == 3
    assert len(verified.quotes) == 3
    assert len({q.review_id for q in verified.quotes}) == 3
    assert len(verified.action_ideas) == 3
    assert verified.word_count <= 250
    assert contains_pii(verified.rendered_note) == []
    # 1 taxonomy + 3 classification chunks (44 / 20 -> 20, 20, 4) + 1 synthesis = 5 calls
    assert len(client.calls) == 5


def test_repair_path_paraphrased_quote_replaced_on_retry() -> None:
    raw_reviews, _ = load_from_path(FIXTURES_DIR / "sample_reviews.json")
    client = MockLLMClient(handler=_build_happy_handler(paraphrase_first_quote=True))

    verified, _ = analyze_from_raw(
        raw_reviews,
        client,
        _settings(batch_size=25),
        run_date=dt.date(2026, 12, 5),
    )

    assert verified.word_count <= 250
    assert any(c.response_model is QuoteReplacementResponse for c in client.calls)
    replacement_call = next(c for c in client.calls if c.response_model is QuoteReplacementResponse)
    assert "Already used valid review_ids" in replacement_call.user_prompt


def test_repair_path_oversized_draft_compressed_without_altering_quotes() -> None:
    raw_reviews, _ = load_from_path(FIXTURES_DIR / "sample_reviews.json")
    client = MockLLMClient(handler=_build_happy_handler(bloat_first_draft=True))

    verified, _ = analyze_from_raw(
        raw_reviews,
        client,
        _settings(batch_size=25),
        run_date=dt.date(2026, 12, 5),
    )

    assert verified.word_count <= 250
    compression_calls = [c for c in client.calls if c.response_model is CompressionResponse]
    assert len(compression_calls) == 1

    # Verify quotes in VerifiedPulse match the read-only quotes passed into CompressionResponse.
    readonly_section = compression_calls[0].user_prompt.split("Read-only immutable quotes")[1].split(
        "\n\nCurrent theme summaries"
    )[0]
    readonly_json = json.loads(readonly_section[readonly_section.index("[") :])
    assert [q.verbatim_text for q in verified.quotes] == [q["verbatim_text"] for q in readonly_json]
    assert [q.review_id for q in verified.quotes] == [q["review_id"] for q in readonly_json]


def test_exhausted_repair_retries_raises_pipeline_verification_error() -> None:
    raw_reviews, _ = load_from_path(FIXTURES_DIR / "sample_reviews.json")
    client = MockLLMClient(handler=_build_happy_handler(always_paraphrase=True))

    with pytest.raises(PipelineVerificationError) as exc_info:
        analyze_from_raw(
            raw_reviews,
            client,
            _settings(batch_size=25),
            run_date=dt.date(2026, 12, 5),
            max_repair_retries=2,
        )

    assert [e.code for e in exc_info.value.verification_result.errors] == ["NON_VERBATIM_QUOTE"]
    replacement_calls = [c for c in client.calls if c.response_model is QuoteReplacementResponse]
    assert len(replacement_calls) == 2


def test_classify_retry_and_catchall_and_deterministic_tiebreak() -> None:
    reviews = [
        SanitizedReview(
            review_id=f"rev_{i}",
            store="play_store",
            rating=1 if i < 2 else 4,
            title="Feedback",
            text=f"Detailed user feedback number {i} about the product.",
            date=dt.date(2026, 12, 1),
        )
        for i in range(4)
    ]
    themes = _GROWW_THEMES[:3]

    # Call 1: assigns rev_0 validly, invents bad theme for rev_1, omits rev_2 and rev_3.
    # Call 2 (retry for missing): assigns rev_1 and rev_2, still omits rev_3 -> catchall.
    client = MockLLMClient(
        responses=[
            ClassificationBatchResponse(
                classifications=[
                    ReviewClassification(review_id="rev_0", theme_id="onboarding_kyc"),
                    ReviewClassification(review_id="rev_1", theme_id="invented_theme"),
                ]
            ),
            ClassificationBatchResponse(
                classifications=[
                    ReviewClassification(review_id="rev_1", theme_id="onboarding_kyc"),
                    ReviewClassification(review_id="rev_2", theme_id="payments_upi"),
                ]
            ),
        ]
    )

    classified, final_themes = classify_reviews(
        reviews, themes, client, batch_size=10, max_themes=5
    )
    assert len(classified) == 4
    assert len(final_themes) == 4  # added catch-all within 5-theme budget
    assert classified[3].theme_id == "other_unclear"

    # Tiebreak check (ANA-05): theme_a (count 2, avg 2.0) beats theme_b (count 2, avg 4.0)
    tied_reviews = [
        SanitizedReview(
            review_id="t1", store="play_store", rating=2, title="", text="a b c d", date=dt.date(2026, 12, 1)
        ),
        SanitizedReview(
            review_id="t2", store="play_store", rating=2, title="", text="a b c d", date=dt.date(2026, 12, 1)
        ),
        SanitizedReview(
            review_id="t3", store="play_store", rating=4, title="", text="a b c d", date=dt.date(2026, 12, 1)
        ),
        SanitizedReview(
            review_id="t4", store="play_store", rating=4, title="", text="a b c d", date=dt.date(2026, 12, 1)
        ),
    ]
    tied_cls = [
        ReviewClassification(review_id="t1", theme_id="payments_upi"),
        ReviewClassification(review_id="t2", theme_id="payments_upi"),
        ReviewClassification(review_id="t3", theme_id="onboarding_kyc"),
        ReviewClassification(review_id="t4", theme_id="onboarding_kyc"),
    ]
    ranked, _, _ = aggregate_themes(tied_reviews, tied_cls, _GROWW_THEMES[:2], top_n=2)
    assert [t.theme_id for t in ranked] == ["payments_upi", "onboarding_kyc"]


def test_stratified_sample_balances_skew_and_run_analysis_fails_fast_on_sparse_data() -> None:
    window_start = dt.date(2026, 9, 12)
    window_end = dt.date(2026, 12, 5)
    skewed: list[SanitizedReview] = []
    # 130 Play Store 1-star reviews + 20 App Store 5-star reviews
    for i in range(130):
        d = dt.date(2026, 11, 20) if i % 2 == 0 else dt.date(2026, 9, 20)
        text = f"Play store complaint number {i} about payments"
        skewed.append(
            SanitizedReview(
                review_id=compute_review_id("play_store", d, "", text),
                store="play_store",
                rating=1,
                title="",
                text=text,
                date=d,
            )
        )
    for i in range(20):
        d = dt.date(2026, 11, 25)
        text = f"App store praise number {i} for smooth SIP"
        skewed.append(
            SanitizedReview(
                review_id=compute_review_id("app_store", d, "", text),
                store="app_store",
                rating=5,
                title="",
                text=text,
                date=d,
            )
        )

    sample = build_stratified_sample(skewed, window_start, window_end, max_sample=120)
    assert len(sample) == 120
    assert any(r.store == "app_store" and r.rating == 5 for r in sample)
    assert any(r.date < dt.date(2026, 10, 24) for r in sample)

    # Fewer than 3 quote-eligible reviews fails fast before any LLM call
    sparse = [
        SanitizedReview(
            review_id="s1", store="play_store", rating=1, title="", text="Bad", date=dt.date(2026, 12, 1)
        ),
        SanitizedReview(
            review_id="s2", store="play_store", rating=1, title="", text="Slow app", date=dt.date(2026, 12, 2)
        ),
        SanitizedReview(
            review_id="s3",
            store="play_store",
            rating=1,
            title="",
            text="Only one long enough review here",
            date=dt.date(2026, 12, 3),
        ),
    ]
    client = MockLLMClient()
    with pytest.raises(InsufficientDataError):
        run_analysis(sparse, client, _settings(), window_start=window_start, window_end=window_end)
    assert client.calls == []


def test_openai_compatible_llm_client_retries_and_parses_fenced_json() -> None:
    attempts = {"n": 0}
    sleeps: list[float] = []

    def transport_handler(request: httpx.Request) -> httpx.Response:
        attempts["n"] += 1
        assert request.headers["Authorization"] == "Bearer test-groq-key"
        if attempts["n"] == 1:
            return httpx.Response(
                429,
                headers={"Retry-After": "12"},
                json={"error": "rate limit"},
            )
        payload = {
            "usage": {"total_tokens": 7600},
            "choices": [
                {
                    "message": {
                        "content": (
                            "```json\n"
                            + json.dumps(
                                {
                                    "themes": [
                                        {
                                            "theme_id": "payments_upi",
                                            "label": "Payments & UPI",
                                            "description": "UPI mandate issues.",
                                        }
                                    ]
                                }
                            )
                            + "\n```"
                        )
                    }
                }
            ],
        }
        return httpx.Response(200, json=payload)

    clock = {"now": 100.0}

    def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)
        clock["now"] += seconds

    http_client = httpx.Client(transport=httpx.MockTransport(transport_handler))
    llm = build_llm_client(
        LLMSettings(
            provider="groq",
            model="openai/gpt-oss-120b",
            temperature=0.1,
            rpm_limit=30,
            tpm_limit=8000,
        ),
        environ={"GROQ_API_KEY": "test-groq-key"},
        client=http_client,
    )
    llm._sleep_fn = fake_sleep
    llm._clock_fn = lambda: clock["now"]

    res = llm.complete_json("System", "User", TaxonomyResponse)
    assert attempts["n"] == 2
    assert sleeps == [12.0]
    assert res.themes[0].theme_id == "payments_upi"

    # Next immediate call sees 7600 tokens used within 60s and paces until window resets
    sleeps.clear()
    res2 = llm.complete_json("System", "User", TaxonomyResponse)
    assert res2.themes[0].theme_id == "payments_upi"
    assert len(sleeps) == 1
    assert sleeps[0] > 40.0

    with pytest.raises(LLMClientError, match="GROQ_API_KEY"):
        build_llm_client(LLMSettings(provider="groq"), environ={})
