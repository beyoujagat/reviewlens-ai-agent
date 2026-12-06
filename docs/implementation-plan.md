# Detailed Phase-Wise Implementation Plan: ReviewLens AI Agent (Groww)

> Grounded in [problemStatement.md](file:///c:/Users/jagat/AI-Projects/reviewlens-ai-agent/docs/problemStatement.md) and [architecture.md](file:///c:/Users/jagat/AI-Projects/reviewlens-ai-agent/docs/architecture.md).

---

## 0. Implementation Conventions & Technical Stack

- **Runtime:** Python `>=3.11` (typed dataclasses/Pydantic v2, `pytest` for tests).
- **Primary Dependencies:**
  - `pydantic>=2.7` (strict schema validation for review records, LLM JSON responses, pulse contracts, and config).
  - `mcp>=1.0` (official Python MCP client SDK for `stdio` / `sse` server connections).
  - `httpx>=0.27` (used only for optional unauthenticated public store RSS/feed fetches and LLM provider HTTP/SDK calls—never for Google Docs or Gmail APIs).
  - Optional public Play Store helper (`google-play-scraper`) isolated behind `--fetch-public`.
- **LLM Provider Abstraction:** Keep a thin `LLMClient` protocol (`complete_json(system, user, schema) -> dict`) so any structured-output model (Gemini, OpenAI, Anthropic, or local mock) can be swapped via config without touching `analyze/`.
- **Zero-Secret Rule:** No API keys, OAuth tokens, or personal email addresses committed to git. Secrets live in `.env` or the host's MCP server configuration.

---

## Phase Overview

| Phase | Scope | Modules Created | Verification Gate |
| :--- | :--- | :--- | :--- |
| **Phase 0** | Scaffolding, Config & Typed Contracts | `pyproject.toml`, `config/*`, `src/models.py`, `src/config.py` | `pytest` runs; config & Pydantic validation tests pass |
| **Phase 1** | Public Ingestion & Identity Stripping | `src/ingest/*`, `tests/fixtures/*` | CSV/JSON & public RSS parse to `SanitizedReview`; 0 identity keys |
| **Phase 2** | Windowing, Dedup & Fintech PII Scrubber | `src/sanitize/*`, `tests/test_sanitize.py` | Date boundary, dedup, and 7 PII pattern tests pass |
| **Phase 3** | Deterministic Verifier & Note Renderer | `src/verify/*`, `tests/test_verify.py` | Rejects >5 themes, paraphrased quotes, PII, >250 words |
| **Phase 4** | 3-Pass LLM Clustering & Repair Loop | `src/analyze/*`, `tests/test_pipeline_dry_run.py` | Mocked E2E run produces `VerifiedPulse` + exercises retry loop |
| **Phase 5** | MCP Delivery Adapters & CLI | `src/deliver/*`, `src/cli.py`, `tests/test_deliver.py` | `--dry-run` works on fixtures; Docs & Gmail MCP mocks verified |
| **Phase 6** | Live Groww Run, Audit & Docs | `README.md`, live run verification | Real 8–12 wk pulse delivered to Docs + Gmail Draft; audited |

---

## Phase 0: Project Scaffolding, Config & Domain Contracts

**Goal:** Lock down project structure, configuration validation, and all Pydantic schemas before writing pipeline logic.

### Detailed Tasks
1. **Repository & Packaging (`pyproject.toml`, `.gitignore`):**
   - Configure `pyproject.toml` with package discovery under `src/`, pytest `pythonpath = ["."]`, and dev dependencies (`pytest`, `pytest-asyncio`, `ruff`).
   - `.gitignore`: ignore `.venv/`, `.env`, `artifacts/`, `config/settings.json`, `config/mcp_servers.json`, `__pycache__/`, `.pytest_cache/`.
2. **Configuration Templates:**
   - `config/settings.example.json`:
     ```json
     {
       "product": {
         "name": "Groww",
         "play_store_id": "com.nextbillion.groww",
         "play_store_hl": "en_IN",
         "app_store_id": "1404871703",
         "app_store_country": "in"
       },
       "pipeline": {
         "window_weeks": 12,
         "max_themes": 5,
         "top_themes": 3,
         "quote_count": 3,
         "action_count": 3,
         "max_words": 250,
         "target_draft_words": 220,
         "batch_size": 20,
         "taxonomy_sample_size": 60
       },
       "llm": {
         "provider": "groq",
         "model": "openai/gpt-oss-120b",
         "temperature": 0.1,
         "rpm_limit": 30,
         "tpm_limit": 8000
       },
       "delivery": {
         "doc_title_prefix": "Groww Weekly Review Pulse",
         "existing_doc_id": null,
         "recipient_alias": "me@example.com"
       }
     }
     ```
   - `.env.example`: `GROQ_API_KEY` and `REVIEWLENS_RECIPIENT_ALIAS` (your personal email/alias for Gmail drafts).
   - `config/mcp_servers.example.json`:
     ```json
     {
       "google_docs": {
         "transport": "stdio",
         "command": "npx",
         "args": ["-y", "<your-google-docs-mcp-server>"],
         "tools": {
           "create_doc": { "name": "create_document", "title_arg": "title", "content_arg": "content" },
           "update_doc": { "name": "update_document", "doc_id_arg": "documentId", "content_arg": "content" }
         },
         "response_fields": { "doc_id": "documentId", "doc_url": "url" }
       },
       "gmail": {
         "transport": "stdio",
         "command": "npx",
         "args": ["-y", "<your-gmail-mcp-server>"],
         "tools": {
           "create_draft": { "name": "create_draft", "to_arg": "to", "subject_arg": "subject", "body_arg": "body" }
         },
         "response_fields": { "draft_id": "id" }
       }
     }
     ```
3. **Config Loader (`src/config.py`):**
   - `load_settings(path: Path) -> AppSettings` validating `8 <= window_weeks <= 12`, `max_themes <= 5`, `top_themes <= 3`, `max_words <= 250`.
   - `load_mcp_config(path: Path) -> McpServersConfig`.
4. **Domain Models (`src/models.py`):**
   - `SanitizedReview`: `review_id: str`, `store: Literal["play_store", "app_store"]`, `rating: Literal[1,2,3,4,5]`, `title: str`, `text: str`, `date: date`.
   - `ThemeDefinition`: `theme_id: str`, `label: str`, `description: str`.
   - `ReviewClassification`: `review_id: str`, `theme_id: str`.
   - `ThemeSummary`: `theme_id: str`, `label: str`, `review_count: int`, `share_pct: float`, `avg_rating: float`, `summary: str`, `sample_review_ids: list[str]`.
   - `QuoteCandidate`: `review_id: str`, `store: Literal["play_store", "app_store"]`, `rating: int`, `verbatim_text: str`.
   - `ActionIdea`: `theme_id: str`, `audience: Literal["Product/Growth", "Support", "Leadership"]`, `action: str`.
   - `DraftPulse` & `VerifiedPulse`: includes `window_start`, `window_end`, `total_reviews_analyzed`, `all_themes`, `top_themes`, `quotes`, `action_ideas`, `rendered_note`, `word_count`.
   - `VerificationResult`: `passed: bool`, `errors: list[VerificationError]` (with structured `code`: `TOO_MANY_THEMES | NON_VERBATIM_QUOTE | PII_DETECTED | WORD_LIMIT_EXCEEDED | INVALID_COUNTS`, `detail: str`, `offending_ids: list[str]`).
   - `DeliveryReceipt`: `run_id`, `executed_at`, `doc_id`, `doc_url`, `gmail_draft_id`, `dry_run`, `status: Literal["dry_run", "partial", "delivered"]`.

### Verification Gate
- `pytest tests/test_config.py` confirms valid defaults load and out-of-range settings (e.g., `window_weeks=15`, `max_themes=6`, `max_words=300`) raise `ValidationError`.

---

## Phase 1: Public Review Ingestion & Normalization (`src/ingest/`)

**Goal:** Parse public Play Store and App Store review data into canonical `SanitizedReview` objects while discarding reviewer identity fields immediately.

### Detailed Tasks
1. **Identity-Field Allowlist & Stripper (`src/ingest/normalize.py`):**
   - Use an **allowlist** (`store`, `rating`, `title`, `text`, `date`) rather than a denylist so unexpected export columns (`reviewer_name`, `author_uri`, `device_model`, `reply_user`, `ip`) are never carried forward.
   - Normalize dates from ISO-8601 (`2026-11-14T10:22:00Z`), epoch timestamps, or Play Console CSV formats (`Nov 14, 2026`) into `datetime.date`.
   - Clamp/validate `rating` (`1..5`); drop malformed rows and log count in ingestion stats (`IngestionStats`).
   - Compute deterministic `review_id = sha256(f"{store}|{iso_date}|{title.strip()}|{text.strip()}".encode()).hexdigest()[:16]`.
2. **File Export Loaders (`src/ingest/loaders.py`):**
   - `load_from_path(path: Path, default_store: str | None = None) -> tuple[list[SanitizedReview], IngestionStats]`
   - Support `.json` (array of objects or `{ "reviews": [...] }`) and `.csv` (UTF-8 / UTF-8-SIG, flexible header mapping such as `content`/`body`/`Review Text` → `text`, `score`/`Star Rating` → `rating`, `at`/`Review Submit Date` → `date`).
3. **Optional Public Feed Fetchers (`src/ingest/fetchers.py`):**
   - `fetch_app_store_rss(app_id: str, country: str = "in", max_pages: int = 10) -> list[dict]`: queries Apple's public `https://itunes.apple.com/{country}/rss/customerreviews/page={p}/id={app_id}/sortby=mostrecent/json`, stopping once reviews fall older than `window_weeks + 1`.
   - `fetch_play_store_public(package_id: str, lang: str = "en", country: str = "in", cutoff_date: date) -> list[dict]`: wraps `google-play-scraper` (`reviews(...)` with `Sort.NEWEST`, `0.5–1.0s` jittered delay between continuation tokens, stopping at `cutoff_date`).
   - **Never** require store login credentials or headless browser automation.
   - Save normalized public snapshot to `artifacts/cache/<date>_public_export.json` (already stripped of identity fields) so subsequent runs can use `--from-export`.
4. **Realistic Test Fixtures (`tests/fixtures/`):**
   - `sample_reviews.json` (~50 anonymized Groww reviews spanning 14 weeks, mixing Play Store & App Store):
     - ~10–12 reviews per core Groww theme (`Onboarding & KYC`, `Payments & UPI`, `Order Execution & Charts`, `Withdrawals & Settlements`, `Statements & App Stability`).
     - 5 reviews older than 12 weeks (to test date-window cutoff).
     - 3 duplicate reviews (to test deduplication).
     - 4 reviews containing synthetic PII (`rahul.test@gmail.com`, `+91 9876543210`, `rahul@okaxis`, `ABCDE1234F`) alongside normal terms (`SIP`, `IPO`, `₹1,500`, `T+1`).
   - `sample_play_console.csv` (~10 rows testing CSV header variants and Play Console date formats).

### Verification Gate
- `pytest tests/test_ingest.py` passes:
  - Raw records containing `userName` / `device` / `email` produce `SanitizedReview` dicts containing strictly the 6 allowed fields.
  - CSV and JSON loaders normalize dates and missing titles identically.

---

## Phase 2: Windowing, Deduplication & PII Scrubber (`src/sanitize/`)

**Goal:** Guarantee that only deduplicated, in-window, PII-free reviews reach Stage 3.

### Detailed Tasks
1. **Windowing & Deduplication (`src/sanitize/filter.py`):**
   - `filter_reviews(reviews: list[SanitizedReview], run_date: date, window_weeks: int) -> tuple[list[SanitizedReview], FilterStats]`
   - Window: `window_start = run_date - timedelta(weeks=window_weeks)`; retain `window_start <= r.date <= run_date`.
   - Deduplicate by `review_id` (preserving first occurrence).
   - Flag short/empty reviews (`len(r.text.split()) < 3 and len(r.title.split()) < 3`): exclude from quote eligibility (`quote_eligible = False` or filter out of text clustering while keeping counts in `FilterStats`), so quotes are always meaningful sentences.
2. **Deterministic PII Scrubber (`src/sanitize/pii.py`):**
   - Implement `scrub_pii(text: str) -> tuple[str, list[str]]` (returns cleaned text + list of matched rule names for audit logging) and `contains_pii(text: str) -> list[str]`.
   - Ordered regex pipeline (order matters to avoid partial overlaps):
     1. **Tokenized / Query URLs:** `https?://\S+` → `[URL]`
     2. **Emails:** `[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}` → `[EMAIL]`
     3. **UPI IDs:** `\b[a-zA-Z0-9._-]{2,}@[a-zA-Z]{2,}\b` (after email pass, catches `user@okicici`, `name@ybl`, `9876543210@paytm`) → `[UPI_ID]`
     4. **PAN Pattern (India):** `\b[A-Z]{5}[0-9]{4}[A-Z]\b` (case-insensitive opt-in or uppercase) → `[ID]`
     5. **Phone Numbers:** `(?:\+91[\-\s]?)?[6-9]\d{9}\b` and general `(?:\+\d{1,3}[\-\s]?)?(?:\d[\-\s]?){10,12}\b` → `[PHONE]`
     6. **Long Numeric Account / Order / Aadhaar / Folio IDs:** `\b\d[\d\s\-]{6,}\d\b` (8+ digits; avoids matching `₹500`, `2026`, or `24x7`) → `[ID]`
     7. **Social Handles:** `(?:^|\s)@[A-Za-z0-9_]{2,}` → ` [HANDLE]`
   - Scrub both `review.title` and `review.text` **before** any disk cache or LLM prompt is constructed.
3. **Tests (`tests/test_sanitize.py`):**
   - Boundary tests: `run_date - 12 weeks` included; `run_date - 12 weeks - 1 day` excluded; future-dated anomaly `> run_date` excluded.
   - PII tests: verifies emails, `+91`/10-digit phones, `user@okhdfcbank`, PAN, 12-digit Aadhaar/order IDs, and `@handles` are redacted, while `SIP of ₹5000`, `T+1 settlement`, `IPO allotment 2026`, and `NSE/BSE` remain untouched.

### Verification Gate
- `pytest tests/test_sanitize.py` passes 100%.

---

## Phase 3: Deterministic Constraint Verifier & Note Renderer (`src/verify/`)

**Goal:** Implement the hard validation firewall and canonical note formatter so all outputs satisfy `problemStatement.md` invariants.

### Detailed Tasks
1. **Canonical Weekly Note Renderer (`src/verify/render.py`):**
   - `render_pulse_markdown(pulse: DraftPulse | VerifiedPulse) -> str`
   - Keep formatting ultra-tight so boilerplate overhead stays under ~35 words, leaving ~215 words for actual insights and quotes:
     ```markdown
     # Groww Weekly Review Pulse ({window_start} to {window_end})
     **Sample:** {total_reviews_analyzed} reviews · **Avg:** {avg_rating:.1f}★

     ## Top 3 Themes
     1. **{theme.label}** ({theme.review_count}, {theme.share_pct:.0f}%, {theme.avg_rating:.1f}★): {theme.summary}
     2. ...
     3. ...

     ## User Voices
     - "{quote.verbatim_text}" — *{store_label}, {quote.rating}★*
     - ...
     - ...

     ## Next Actions
     - **[{action.audience}]** {action.action}
     - ...
     - ...
     ```
   - `count_words(text: str) -> int`: strips markdown heading markers (`#`, `**`, `-`, `*`) or counts whitespace-separated tokens consistently (`len(re.findall(r"\S+", text))`), ensuring the stricter raw whitespace token count is `<= 250` so any external word counter also reads `<= 250`.
2. **Constraint Checks (`src/verify/checks.py`):**
   - `verify_pulse(draft: DraftPulse, reviews_by_id: dict[str, SanitizedReview], settings: AppSettings) -> tuple[VerifiedPulse | None, VerificationResult]`
   - Four mandatory checks:
     1. **Theme & Item Cardinality:**
        - `1 <= len(draft.all_themes) <= settings.pipeline.max_themes` (`5`)
        - `len(draft.top_themes) == min(3, len(draft.all_themes))`
        - `len(draft.quotes) == 3` (unless dataset has `< 3` eligible reviews, in which case fail early in ingest/sanitize with clear error)
        - `len(draft.action_ideas) == 3`, each `action.theme_id` references a valid theme in `all_themes`.
     2. **Verbatim Quote Verification:**
        - Normalize whitespace (`" ".join(s.split())`) on both `quote.verbatim_text` and `reviews_by_id[quote.review_id].text`.
        - Assert `quote.review_id in reviews_by_id` AND `norm_quote in norm_review_text` AND `len(norm_quote.split()) >= 4` (prevents trivial 1-word matches like `"bad"`).
        - Assert all 3 quotes come from distinct `review_id`s.
     3. **Second-Pass Zero-PII Check:**
        - Run `contains_pii(rendered_note)` across the entire formatted note; fail with `PII_DETECTED` if any pattern matches.
     4. **Word Budget Check:**
        - Assert `count_words(rendered_note) <= 250`; fail with `WORD_LIMIT_EXCEEDED` and include exact `word_count` delta in `VerificationError.detail`.
3. **Tests (`tests/test_verify.py`):**
   - Valid `DraftPulse` passes and returns `VerifiedPulse`.
   - Paraphrased quote (1 word altered), missing `review_id`, duplicate `review_id`, `6` themes in `all_themes`, `251`-word note, and leaked phone number each trigger the exact expected `VerificationError.code`.

### Verification Gate
- `pytest tests/test_verify.py` passes all pass/fail assertions.

---

## Phase 4: Theme Clustering & Pulse Synthesis (`src/analyze/`)

**Goal:** Build the 3-pass LLM workflow and wire it into a deterministic verify-and-repair loop.

### Detailed Tasks
1. **LLM Client Abstraction (`src/analyze/llm.py`):**
   - Define `LLMClient` protocol with `complete_json(system_prompt: str, user_prompt: str, response_model: type[BaseModel]) -> BaseModel`.
   - Implement provider adapter(s) + a `MockLLMClient` for deterministic offline testing.
2. **Pass 1 — Theme Taxonomy Induction (`src/analyze/taxonomy.py`):**
   - Build a stratified sample of up to `60` (`taxonomy_sample_size`, configurable up to `120`) sanitized reviews (balanced across `1–2★`, `3★`, `4–5★` and recent vs. older half of the window) to stay well within Groq `openai/gpt-oss-120b` `8K TPM` limits.
   - Prompt constraints:
     - Return `3` to `5` mutually exclusive themes tailored to Groww (`Onboarding & KYC`, `Payments & UPI`, `Order Execution & Pricing`, `Withdrawals & Settlements`, `Statements, Tax & App UX` as domain guidance, adapting to what actually appears in the batch).
     - Assign stable `slug` `theme_id`s.
3. **Pass 2 — Batch Classification & Deterministic Aggregation (`src/analyze/classify.py`):**
   - Split all sanitized reviews into chunks of `batch_size` (`20`), sending `{ review_id, rating, title, text }` + the `<= 5` `ThemeDefinition`s.
   - Validate every batch response: ensure every input `review_id` is assigned exactly one valid `theme_id` (retry missing/invalid IDs once; fallback to a designated catch-all theme within the 5-theme budget if still missing).
   - **Deterministic Ranking (No LLM Math):**
     - Compute `review_count`, `share_pct`, and `avg_rating` per theme in Python.
     - Rank themes by `(-review_count, avg_rating, theme_id)` and slice the top 3 for `top_themes`.
4. **Pass 3 — Pulse Synthesis (`src/analyze/synthesize.py`):**
   - For each of the Top 3 themes, select up to `15` representative sanitized reviews (prioritizing recent, substantive reviews with length `10..60` words so quotes fit the 250-word budget).
   - Prompt the LLM to return structured JSON matching `DraftPulseContent`:
     - 1 concise summary sentence per Top 3 theme (`<= 18` words each).
     - 3 verbatim quote selections (`review_id` + exact substring copied character-for-character from that review's `text`, `<= 20` words each).
     - 3 concrete action ideas (1 per top theme where possible, tagged `Product/Growth`, `Support`, or `Leadership`, `<= 16` words each).
5. **Verify-and-Repair Orchestrator (`src/analyze/pipeline.py`):**
   - Flow: `taxonomy -> classify -> rank -> synthesize -> verify`.
   - If `verify` fails with `NON_VERBATIM_QUOTE`: re-prompt only quote replacement for the offending `review_id`s (max `2` retries).
   - If `verify` fails with `WORD_LIMIT_EXCEEDED`: call a focused compression prompt on theme summaries and action ideas—explicitly passing `quotes` as read-only immutable fields—with exact word budget (`target = 250 - overhead_words - quote_words - 10`), max `2` retries.
   - If still failing after retries, raise a structured `PipelineVerificationError` rather than silently publishing unverified output.
6. **Integration Test (`tests/test_pipeline_dry_run.py`):**
   - Test happy path on `tests/fixtures/sample_reviews.json`.
   - Test repair path #1: `MockLLMClient` returns a paraphrased quote on attempt 1 and a verbatim quote on attempt 2 → succeeds.
   - Test repair path #2: `MockLLMClient` returns a 280-word draft on attempt 1 and a 215-word compressed draft on attempt 2 → succeeds without altering verbatim quotes.

### Verification Gate
- `pytest tests/test_pipeline_dry_run.py` passes all scenarios.

---

## Phase 5: MCP Delivery Adapters & CLI Orchestrator (`src/deliver/`, `src/cli.py`)

**Goal:** Deliver verified pulses to Google Docs and Gmail Drafts strictly via MCP servers, with local artifact persistence and idempotent retry support.

### Detailed Tasks
1. **Delivery Ports & MCP Client (`src/deliver/ports.py`, `src/deliver/mcp_client.py`):**
   - Protocols:
     - `DocsPort.publish_pulse(title: str, content: str, existing_doc_id: str | None = None) -> tuple[str, str]` (returns `(doc_id, doc_url)`).
     - `GmailPort.create_draft(to: str, subject: str, body: str) -> str` (returns `draft_id`).
   - `McpDocsAdapter` & `McpGmailAdapter`:
     - Uses `mcp.ClientSession` (`stdio_client` or `sse_client` based on `config/mcp_servers.json`).
     - Maps tool names and argument keys dynamically from `config/mcp_servers.json` (`tools.create_doc`, `tools.create_draft`), parses tool JSON/text response to extract `doc_id`, `doc_url`, and `draft_id`.
     - Explicit guardrail: adapter exposes **only** draft creation (`create_draft`)—never exposes or calls a `send_email` / `send_message` tool.
2. **Run Artifacts & Idempotency (`src/deliver/artifacts.py`):**
   - Create `run_id = YYYY-MM-DD_<short_hash>` under `artifacts/runs/<run_id>/`:
     - `pulse.json` (`VerifiedPulse` serialized)
     - `pulse.md` (`rendered_note`)
     - `themes.json` (full `<= 5` theme breakdown + counts for auditability)
     - `receipt.json` (`DeliveryReceipt`)
   - Save `pulse.json` and `pulse.md` **before** calling MCP delivery so `--deliver-only <run_id>` can retry Stage 5 if an MCP server times out or needs re-auth, without spending LLM tokens again.
   - If Docs succeeds (`doc_url` captured in `receipt.json` with `status: "partial"`) and Gmail fails, `--deliver-only <run_id>` skips re-creating the Doc and only creates the Gmail draft.
3. **Email Draft Composer (`src/deliver/email_body.py`):**
   - Composes draft body containing:
     - Direct link to the Google Doc (`Google Doc: {doc_url}`)
     - The full `<= 250`-word `VerifiedPulse.rendered_note` inline so recipients can read it right in Gmail.
4. **CLI (`src/cli.py`):**
   - Commands / flags:
     - `--from-export <path>` (repeatable for Play Store + App Store exports)
     - `--fetch-public` (pulls unauthenticated public feeds, saves stripped snapshot)
     - `--window-weeks <8..12>` (overrides config)
     - `--run-date <YYYY-MM-DD>` (for reproducible backfills/testing; defaults to today)
     - `--dry-run` (executes Stages 1–4, writes artifacts, prints `pulse.md` + verification metrics, skips MCP)
     - `--deliver-only <run_id>` (skips Stages 1–4, runs Stage 5 from `artifacts/runs/<run_id>/pulse.json`)
     - `--config <path>` / `--mcp-config <path>`
5. **Tests (`tests/test_deliver.py`):**
   - Fake in-memory `DocsPort` & `GmailPort` verify:
     - `pulse.json` & `receipt.json` written correctly.
     - `--dry-run` never invokes `DocsPort` or `GmailPort`.
     - Partial delivery recovery: when `DocsPort` succeeds and `GmailPort` raises, `receipt.json` saves `doc_id`/`doc_url` and `--deliver-only` creates only the Gmail draft on retry.

### Verification Gate
- Full `pytest` suite passes.
- CLI dry run executes cleanly:
  `python -m src.cli --from-export tests/fixtures/sample_reviews.json --run-date 2026-12-05 --dry-run`

---

## Phase 6: Live Groww Validation, Compliance Audit & Documentation

**Goal:** Prove end-to-end correctness with real public Groww reviews and live Google Docs / Gmail MCP servers.

### Detailed Tasks
1. **Live Data Dry Run:**
   - Pull or export last 8–12 weeks of public Groww reviews (`com.nextbillion.groww`).
   - Run with `--dry-run` and inspect `artifacts/runs/<run_id>/pulse.md` and `themes.json`.
2. **Live MCP Smoke Test:**
   - Configure `config/mcp_servers.json` with environment's Google Docs and Gmail MCP servers.
   - Run `python -m src.cli --deliver-only <run_id>`.
   - Verify in Google Docs that the weekly pulse document exists and is readable, and in Gmail that a **Draft** (not sent) exists addressed to the configured alias with the pulse and Doc link.
3. **Final Constraint Audit Checklist (from [problemStatement.md](file:///c:/Users/jagat/AI-Projects/reviewlens-ai-agent/docs/problemStatement.md)):**
   - [ ] Reviews sourced strictly from public exports/feeds within 8–12 week window.
   - [ ] At most 5 themes clustered; Top 3 highlighted in pulse.
   - [ ] 3 verbatim user quotes confirmed present in input reviews.
   - [ ] 3 concrete action ideas grounded in the Top 3 themes.
   - [ ] Note word count `<= 250` words.
   - [ ] Zero PII (no names, handles, emails, phones, UPI IDs, PANs, or device IDs) in `pulse.md`, Google Doc, or Gmail draft.
   - [ ] Google Docs & Gmail integrated exclusively via MCP servers.
4. **Documentation (`README.md`):**
   - Document prerequisites, `.env` / `config/settings.json` / `config/mcp_servers.json` setup, and exact CLI commands for dry-run, live run, and delivery retry.

### Exit Criteria
- All automated tests pass (`pytest`).
- Live Google Doc and Gmail draft verified against every item in the constraint audit checklist.

---

## Post-Phase 6 Extensions (Live MCP, Structured Docs & Web Dashboard)

- **Streamable HTTP & Two-Step Docs MCP (`src/config.py`, `src/deliver/mcp_client.py`):** Added `streamable_http` transport, `${ENV_VAR}` header expansion (`MCP_AUTH_TOKEN`), two-step `create_doc` + `update_doc` support, and `load_mcp_config_from_env()` for Render deployment without local config files.
- **Structured Google Doc Formatter (`src/verify/render.py`):** Added `render_google_doc_pulse` to render aligned theme tables, Unicode share bar graphs, clean verbatim quotes, and an aligned Next Actions table for plain-text Docs MCP tools.
- **Compliance Audit (`src/verify/audit.py`, `tests/test_audit.py`):** Programmatic 8-gate audit (`G-02`..`G-08b`) validating run artifacts and verifying zero direct Google Docs/Gmail REST or OAuth imports in `src/`.
- **FastAPI Backend (`src/api/`, `render.yaml`, `tests/test_api.py`):** REST API + background job runner (`/health`, `/api/config`, `/api/runs`, `/api/jobs/generate`, `/api/runs/upload`, `/api/runs/{run_id}/deliver`) ready for Render auto-deploy.
- **Next.js Executive Dashboard (`frontend/`):** SaaS reporting dashboard with theme volume/sentiment charts, cluster donut chart, verbatim voices, stakeholder actions, live pulse generator modal, and server-side `/api/backend/*` proxy ready for Vercel auto-deploy.
