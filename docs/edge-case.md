# Edge Cases & Corner Scenarios: ReviewLens AI Agent (Groww)

> Companion to [problemStatement.md](file:///c:/Users/jagat/AI-Projects/reviewlens-ai-agent/docs/problemStatement.md), [architecture.md](file:///c:/Users/jagat/AI-Projects/reviewlens-ai-agent/docs/architecture.md), and [implementation-plan.md](file:///c:/Users/jagat/AI-Projects/reviewlens-ai-agent/docs/implementation-plan.md).

---

## 1. Ingestion & Store Export Edge Cases (`src/ingest/`)

| ID | Scenario / Trigger | Risk | Required Handling | Test Coverage |
| :--- | :--- | :--- | :--- | :--- |
| **ING-01** | **Missing or `null` review `title`** (standard in Google Play exports vs. Apple App Store RSS) | Schema validation failure or `"None"` stringified into text/hash | Default missing/`null` `title` to `""` before hashing `review_id` and scrubbing PII. | `test_ingest.py` |
| **ING-02** | **UTF-8 BOM, emojis, Devanagari, or Hinglish text** (common in `en_IN` Groww reviews) | `UnicodeDecodeError`, broken CSV header matching, or corrupted word counts | Read CSVs with `utf-8-sig`; strip BOM from headers; preserve Unicode in `text` without dropping non-ASCII reviews. | `test_ingest.py` |
| **ING-03** | **Unexpected identity columns in exports** (`userName`, `author_uri`, `device`, `reviewId`, `replyAuthor`) | Reviewer PII or store-traceable IDs leak into cache/artifacts | Enforce a strict **field allowlist** (`store`, `rating`, `title`, `text`, `date`) at parse time; discard all other keys before writing anything to disk. | `test_ingest.py` |
| **ING-04** | **Malformed dates, epoch ms, or timezone boundary flips (UTC vs. IST `+05:30`)** | Reviews on `window_start` or `run_date` misclassified in/out of window | Normalize all timestamps to a single timezone (`Asia/Kolkata`) before extracting `date`; drop unparseable rows and record count in `IngestionStats`. | `test_ingest.py` |
| **ING-05** | **Rating-only or ultra-short reviews** (`"Good"`, `"👍"`, `""` with `1★`) | Selected as meaningless quote or crashes text chunker | Retain for `total_reviews` & `avg_rating` stats if valid; mark `quote_eligible = False` when `word_count < 4` so they cannot be picked as quotes. | `test_sanitize.py` |
| **ING-06** | **Public feed rate-limit (HTTP 429/503) mid-pagination** | Partial 2-day fetch masquerades as a full 12-week pulse | Use bounded exponential backoff; abort (or require explicit `--allow-partial`) rather than silently running analysis on truncated fetches. | `test_ingest.py` |

---

## 2. Windowing, Deduplication & Fintech PII Edge Cases (`src/sanitize/`)

| ID | Scenario / Trigger | Risk | Required Handling | Test Coverage |
| :--- | :--- | :--- | :--- | :--- |
| **SAN-01** | **Fintech currency/dates mistaken for account IDs** (`₹1,00,000`, `Rs. 50000`, `2026`, `24x7`, `T+1`) | Legitimate complaint context redacted to `[ID]` | Require `>= 8` contiguous/dash-spaced digits for numeric ID redaction and exclude currency-prefixed comma-formatted amounts (`₹`/`Rs`). | `test_sanitize.py` |
| **SAN-02** | **Compound Indian PII in payment/KYC complaints** (`+91-9876543210`, `09876543210`, `name@okicici`, `ABCDE1234F`, 12-digit Aadhaar/order IDs) | Financial/personal identifiers leak to LLM or Google Docs | Run ordered regex passes (`URL` → `EMAIL` → `UPI_ID` → `PAN` → `PHONE` → `ID` → `HANDLE`) on both `title` and `text`. | `test_sanitize.py` |
| **SAN-03** | **Quote candidate contains `[PHONE]` or `[UPI_ID]` placeholder** | Verbatim quote reads awkwardly (`"...sent to [UPI_ID]..."`) | Still safe (zero PII), but rank clean unredacted reviews higher when selecting candidate quotes; fall back to redacted text only if needed. | `test_analyze` |
| **SAN-04** | **Spam / copy-paste duplicate reviews** (same text submitted multiple days or across stores) | Inflates a single user's complaint into a top theme or duplicates quotes | Deduplicate exact `review_id` (`store\|date\|title\|text`), and collapse repeated identical normalized `text` within the window before theme counts/quote picking. | `test_sanitize.py` |
| **SAN-05** | **Future-dated reviews (`date > run_date`) or all reviews older than 12 weeks** | Stale/corrupted window produces misleading or empty weekly pulse | Exclude `date > run_date`; if `0` in-window reviews remain, fail fast with `InsufficientDataError` before calling the LLM. | `test_sanitize.py` |

---

## 3. Clustering, Ranking & Synthesis Edge Cases (`src/analyze/`)

| ID | Scenario / Trigger | Risk | Required Handling | Test Coverage |
| :--- | :--- | :--- | :--- | :--- |
| **ANA-01** | **Dataset yields `< 3` natural themes or `< 3` quote-eligible reviews** (e.g., sparse week) | LLM hallucinates filler themes or fails schema | Fail fast if `< 3` quote-eligible reviews exist; allow `len(top_themes) = min(3, len(all_themes))` when fewer than 3 genuine themes exist. | `test_pipeline_dry_run.py` |
| **ANA-02** | **Extreme store or rating skew** (95% 1★ Play Store vs. 5% App Store) | Pass 1 taxonomy misses iOS-specific or positive themes | Use **stratified sampling** across `(store, rating_bucket, window_half)` for Pass 1; compute true unweighted counts in Pass 2. | `test_pipeline_dry_run.py` |
| **ANA-03** | **Multi-theme review** (`"KYC stuck 10 days and UPI mandate failed"`) | Percentages don't sum to 100% or review double-counted | Assign exactly **1 primary theme** per review in Pass 2 so `sum(theme.review_count) == total_classified`. | `test_pipeline_dry_run.py` |
| **ANA-04** | **LLM omits `review_id`s or invents a `theme_id` in Pass 2 batch** | Silent data loss or `KeyError` during aggregation | Validate every batch response against input `review_id`s and Pass 1 taxonomy; retry missing IDs once, then map leftovers to a catch-all theme within the `<= 5` limit. | `test_pipeline_dry_run.py` |
| **ANA-05** | **Exact volume tie between themes #3 and #4** | Non-deterministic Top 3 selection across runs | Deterministic sort key: `(-review_count, avg_rating, theme_id)` so lower-rated (higher-pain) themes win ties reproducibly. | `test_pipeline_dry_run.py` |

---

## 4. Constraint Verification & Repair Edge Cases (`src/verify/`)

| ID | Scenario / Trigger | Risk | Required Handling | Test Coverage |
| :--- | :--- | :--- | :--- | :--- |
| **VER-01** | **Ellipsis-stitched or punctuation-tweaked quotes** (`"App crashes... fix soon"` or `’` vs `'`) | Violates strict verbatim quote rule or causes false-negative failure | Require **contiguous** substrings (reject `...` stitching). Normalize whitespace (`" ".join(s.split())`) and typographic quotes (`’`→`'`, `“`/`”`→`"`) during comparison. | `test_verify.py` |
| **VER-02** | **Trivial 1–2 word quote match** (`"Bad app"` matches inside a long review) | Passes substring check but delivers zero user insight | Enforce minimum quote length (`>= 4` words) alongside exact substring match. | `test_verify.py` |
| **VER-03** | **Duplicate `review_id` across the 3 quotes** | 2 of 3 quotes come from the same review | Enforce `len({q.review_id for q in quotes}) == 3`; prefer 1 quote per Top 3 theme where possible. | `test_verify.py` |
| **VER-04** | **Word counter discrepancy (`248` prose words vs. `254` markdown tokens)** | External evaluator counts `#`, `-`, or `**` and flags `> 250` | Enforce `<= 250` on the **strictest** count (`re.findall(r"\S+", rendered_note)` including Markdown syntax), targeting `<= 220` during synthesis. | `test_verify.py` |
| **VER-05** | **Compression repair loop alters a verbatim quote to save words** | Fixes word count while silently breaking verbatim integrity | Pass `quotes` as immutable read-only fields to the compression prompt, and re-run the **full** `verify_pulse` suite after every repair attempt (max 2 retries). | `test_pipeline_dry_run.py` |

---

## 5. MCP Delivery & Operational Corner Cases (`src/deliver/`, `src/cli.py`)

| ID | Scenario / Trigger | Risk | Required Handling | Test Coverage |
| :--- | :--- | :--- | :--- | :--- |
| **DEL-01** | **Partial delivery failure** (Google Doc created, Gmail MCP draft call fails/times out) | Re-running pipeline spends LLM tokens again and creates duplicate Google Docs | Persist `pulse.json` before Stage 5 and update `receipt.json` (`status: "partial"`, `doc_id`, `doc_url`) right after Docs succeeds; `--deliver-only <run_id>` skips Docs and retries only Gmail draft creation. | `test_deliver.py` |
| **DEL-02** | **MCP server tool/response format differences** (JSON object vs. plain text containing Doc URL) | Hardcoded JSON field lookup crashes on alternate MCP servers | Configure tool/arg names in `config/mcp_servers.json` and include regex URL extraction fallback (`https://docs.google.com/document/d/[A-Za-z0-9_-]+`) on text responses. | `test_deliver.py` |
| **DEL-03** | **MCP server unauthenticated / expired session** | Cryptic transport crash mid-run | Surface clear error naming the failing MCP server (`google_docs` or `gmail`) so the user can reconnect in the host/MCP config; never fall back to custom OAuth/REST code. | `test_deliver.py` |
| **DEL-04** | **Accidental duplicate live run on same date** | Clutters Google Drive and Gmail Drafts with identical weekly notes | Check `artifacts/runs/` for an existing `delivered` receipt matching `(run_date, window_weeks)` and require `--force` (or update `existing_doc_id` if configured) before writing again. | `test_deliver.py` |
| **DEL-05** | **Email draft accidentally sent instead of saved as draft** | Violates "draft email to yourself" requirement | `GmailPort` binds **only** `create_draft` in `config/mcp_servers.json` and never exposes or invokes any `send_*` tool. | `test_deliver.py` |
