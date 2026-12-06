# Architecture Specification: ReviewLens AI Agent (Groww)

> Derived from [problemStatement.md](file:///c:/Users/jagat/AI-Projects/reviewlens-ai-agent/docs/problemStatement.md).

## 1. Design Goals & Non-Goals

### Design Goals
1. **Deterministic Guardrails Around LLM Synthesis:** The LLM handles semantic tasks (clustering reviews into themes, selecting quotes, proposing actions). Deterministic code handles everything measurable or safety-critical: date windowing, PII stripping, exact theme counts, verbatim quote verification, and the `<= 250` word limit.
2. **MCP-First External Integrations:** Google Docs and Gmail actions execute strictly through configured MCP servers. The codebase holds zero Google OAuth secrets, token refresh logic, or direct `googleapis` REST clients.
3. **Verifiable, Grounded Output:** Every theme count is computed from classified records (not estimated by an LLM), and every user quote is verified as an exact substring of a sanitized input review before delivery.
4. **Compliance by Construction:** Only public review exports/feeds are ingested. Reviewer identity fields are dropped at parse time before intermediate files are written.

### Explicit Non-Goals
- No login-walled store scraping or headless browser automation.
- No multi-tenant web app, message broker, or vector database—an 8–12 week review batch for one app (`com.nextbillion.groww`) fits comfortably in memory and flat JSON/SQLite artifacts.
- No automatic email sending; delivery stops at creating a **Gmail draft** for human review.

---

## 2. End-to-End Pipeline

```mermaid
flowchart TD
    A["Public Review Sources<br/>(Play Store / App Store Exports or Public Feeds)"] --> B["1. Ingest & Normalize<br/>Drop author/device fields at parse time"]
    B --> C["2. Filter & Sanitize (Deterministic)<br/>8–12 wk window · Dedup · PII redaction"]
    C --> D["3. Theme & Synthesize (LLM)<br/>Cluster ≤ 5 themes · Classify batches · Draft pulse"]
    D --> E{"4. Constraint Verifier<br/>(Deterministic Gate)"}
    E -- "Fails: paraphrased quote, >250 words,<br/>PII match, or >5 themes" --> D
    E -- "Passes all checks" --> F["5. MCP Delivery Adapter"]
    F --> G["Google Docs MCP Server<br/>Create/Update Weekly Pulse Doc"]
    F --> H["Gmail MCP Server<br/>Create Draft Email with Note + Doc Link"]
```

---

## 3. Component Architecture

### 3.1 Ingestion & Normalization (`ingest`)
- **Inputs:**
  - **Primary:** Local public review exports (`CSV` / `JSON`) from Play Store / App Store.
  - **Optional Public Fetcher:** Unauthenticated public store feed/API pull for `com.nextbillion.groww` (`hl=en_IN`) and the Groww iOS App Store ID (via Apple's public RSS review endpoint), strictly rate-limited and usable offline via cached exports.
- **Early Identity Stripping:** Fields such as `userName`, `author`, `reviewer_id`, `email`, `device`, or `app_version_build_user` are discarded during parsing—never persisted to disk or passed downstream.
- **Deterministic ID:** Each record gets `review_id = sha256(store + "|" + date + "|" + title + "|" + text)[:16]` for idempotent deduplication.

### 3.2 Windowing & PII Sanitization (`sanitize`)
1. **Time Window:** Keeps reviews where `date` falls inside `[run_date - window_weeks, run_date]`, with `window_weeks` configurable in `[8, 12]` (default `12`). Tracks counts per week so recent spikes vs. 12-week baseline are visible.
2. **Deduplication:** Removes exact duplicates by `review_id` and near-empty reviews (e.g., rating-only or `< 3` words with no actionable text for quoting, while still counting their rating in summary stats if desired).
3. **PII Scrubber (Critical for Fintech):** Groww reviewers frequently paste sensitive financial/personal details into public complaints. Deterministic regex + pattern passes replace matches with placeholders before LLM exposure:
   - Email addresses → `[EMAIL]`
   - Phone numbers (including `+91` / 10-digit Indian mobile patterns) → `[PHONE]`
   - UPI IDs (`<handle>@<psp>`) → `[UPI_ID]`
   - PAN / Aadhaar-shaped identifiers and long numeric account/order/folio IDs (`>= 8` digits) → `[ID]`
   - `@mentions` and tokenized URLs → `[HANDLE]` / `[URL]`

### 3.3 Theme Clustering & Pulse Synthesis (`analyze`)
Splitting classification from prose generation prevents the LLM from inventing theme proportions or misquoting users:

1. **Pass 1 — Theme Taxonomy (Max 5 Themes):**
   - Takes a stratified sample of sanitized reviews (balanced across 1–2★, 3★, and 4–5★ ratings and recent vs. older weeks).
   - Produces **at most 5 mutually exclusive themes** tailored to Groww (e.g., `Onboarding & KYC`, `Payments & UPI`, `Order Execution & Pricing`, `Withdrawals & Settlements`, `Statements, Tax & App UX`).
   - Output is a strict schema: `{ theme_id, label, description }[]` (`1 <= len <= 5`).
2. **Pass 2 — Batch Review Classification:**
   - Assigns every review in the window to one `theme_id` (plus `Other / Unclear` only if strictly needed without exceeding the 5-theme budget, or folded into the closest of the 5 themes) in deterministic batches (e.g., 20 reviews/call to fit `openai/gpt-oss-120b` 8K TPM limits).
   - Python/TS code aggregates exact counts, percentage share, and average rating per theme, then selects the **Top 3 themes** deterministically by review volume (breaking ties by lower average rating / higher negative volume).
3. **Pass 3 — Pulse Synthesis:**
   - Inputs to the LLM: aggregated stats for the Top 3 themes + top representative sanitized reviews (including `review_id` and exact `text`) per theme.
   - Outputs a structured `DraftPulse`:
     - `top_themes` (3 items: theme name, volume/share signal, 1-sentence synthesis)
     - `quotes` (3 items: `{ review_id, store, rating, verbatim_quote }`)
     - `action_ideas` (3 concrete next steps mapped to the themes for Product/Growth, Support, and Leadership)
   - Prompted with an explicit target of `<= 220` words to leave margin under the `250`-word hard cap.

### 3.4 Deterministic Constraint Verifier (`verify`)
No artifact leaves the pipeline until all four checks pass:

| Check | Rule Enforced | On Failure |
| :--- | :--- | :--- |
| **Theme Cardinality** | `len(all_themes) <= 5` and `len(top_themes) <= 3` | Reject taxonomy / truncate to top 3 ranked themes. |
| **Verbatim Quote Integrity** | For every quote, `normalize_ws(quote.text)` must be a literal substring of `normalize_ws(sanitized_review[quote.review_id].text)`. | Reject quote; re-prompt LLM for exact substring from provided `review_id`s (max 2 retries). |
| **Zero-PII Gate** | Re-run PII regex detector across all rendered pulse fields (`top_themes`, `quotes`, `action_ideas`). | Redact or fail run with diagnostic before MCP write. |
| **Word Budget** | Rendered weekly note word count `<= 250` words (whitespace-delimited tokens). | Run bounded compression pass on theme summaries/actions (never altering verbatim quotes) and re-verify. |

### 3.5 MCP Delivery Layer (`deliver`)
The delivery layer acts as an **MCP Client** communicating with two external MCP servers configured in the runtime environment:

- **Interface Separation (`DocsPort` & `GmailPort`):** Different MCP server implementations (e.g., Google Workspace MCP, community `gdocs`/`gmail` MCP servers) expose slightly different tool names and argument shapes. Isolating MCP tool invocation behind thin port adapters keeps the rest of the pipeline independent of a specific MCP server vendor.
- **Google Docs Flow:**
  1. Render `VerifiedPulse` into clean document text/markdown (header with date range + rating snapshot, Top 3 Themes, 3 Verbatim Quotes, 3 Action Ideas).
  2. Call Docs MCP tool to create a titled document (e.g., `Groww Weekly Review Pulse — YYYY-MM-DD`) or update a configured doc ID.
  3. Capture `{ doc_id, doc_url }` from the MCP response.
- **Gmail Draft Flow:**
  1. Build email body containing the `<= 250`-word pulse and the `doc_url` link.
  2. Call Gmail MCP tool to create a **Draft** (`to`: configured self/alias email, `subject`: `Groww Weekly Review Pulse (YYYY-MM-DD)`).
  3. Capture `{ draft_id }` into the local run receipt.
- **Dry-Run Mode:** Supports `--dry-run` to execute Stages 1–4, print the verified pulse and audit metrics (word count, quote verification status, theme distribution), and skip Stage 5 MCP writes.

---

## 4. Data Contracts

```ts
// Stage 1 & 2 output (persisted locally only after PII stripping)
interface SanitizedReview {
  review_id: string;        // 16-char deterministic SHA-256 prefix
  store: "play_store" | "app_store";
  rating: 1 | 2 | 3 | 4 | 5;
  title: string;            // "" if store export omits title
  text: string;             // PII-redacted review body
  date: string;             // ISO-8601 date (YYYY-MM-DD)
}

// Stage 3 classification output
interface ThemeSummary {
  theme_id: string;
  label: string;
  review_count: number;
  share_pct: number;
  avg_rating: number;
  sample_review_ids: string[];
}

// Stage 3 & 4 pulse contract
interface VerifiedPulse {
  window_start: string;     // ISO date
  window_end: string;       // ISO date
  total_reviews_analyzed: number;
  all_themes: ThemeSummary[]; // max 5
  top_themes: ThemeSummary[]; // max 3
  quotes: Array<{
    review_id: string;
    store: "play_store" | "app_store";
    rating: number;
    verbatim_text: string;  // verified exact substring of SanitizedReview.text
  }>;                       // exactly 3
  action_ideas: Array<{
    theme_id: string;
    audience: "Product/Growth" | "Support" | "Leadership";
    action: string;
  }>;                       // exactly 3
  rendered_note: string;    // <= 250 words, 0 PII matches
  word_count: number;
}

// Stage 5 audit receipt
interface DeliveryReceipt {
  run_id: string;
  executed_at: string;
  doc_id: string | null;
  doc_url: string | null;
  gmail_draft_id: string | null;
  dry_run: boolean;
}
```

---

## 5. Failure Modes & Mitigations

| Failure Mode | Impact | Mitigation |
| :--- | :--- | :--- |
| **LLM paraphrases or invents a quote** | Violates "real user quotes, no invented wording" | Substring assertion against `SanitizedReview.text` rejects non-verbatim quotes and triggers targeted re-selection from candidate IDs. |
| **Note exceeds 250 words** | Violates scannable one-page constraint | Programmatic word counter rejects over-budget drafts; automatic compression trims summaries/actions while leaving verbatim quotes untouched. |
| **Reviewer includes phone/UPI/PAN in review** | PII leaks into Google Doc or Gmail draft | Deterministic regex scrubbing at ingestion + second PII assertion gate right before MCP delivery. |
| **Public store endpoint rate-limits or changes HTML** | Ingestion fails | Primary ingestion supports local CSV/JSON public exports; network fetcher uses exponential backoff and caches raw sanitized snapshots. |
| **Too few reviews in a given week** | Sparse weekly signal | Rolling **8–12 week** baseline window provides statistical mass for clustering while highlighting recent-week trends. |
| **MCP server unauthenticated or unreachable** | Delivery fails after analysis | Verified pulse is always saved locally to `artifacts/runs/<run_id>/pulse.md` first; Stage 5 can be retried idempotently without re-running LLM analysis. |

---

## 6. Proposed Repository Layout

```text
reviewlens-ai-agent/
├── docs/
│   ├── problemStatement.txt
│   ├── problemStatement.md
│   └── architecture.md
├── config/
│   ├── settings.example.json     # window_weeks (8-12), target alias, defaults
│   └── mcp_servers.example.json  # Docs & Gmail MCP server definitions (no secrets committed)
├── .env.example                  # LLM API keys, recipient alias & optional MCP/Render overrides
├── render.yaml                   # Render Blueprint for FastAPI backend auto-deploy
├── src/
│   ├── ingest/                   # CSV/JSON export loader + optional public store fetcher
│   ├── sanitize/                 # 8-12 wk filter, dedup, early field drop, PII scrubber
│   ├── analyze/                  # <=5 theme induction, batch classifier, pulse synthesizer
│   ├── verify/                   # Verbatim quote check, word count <=250, PII, renderer & audit
│   ├── deliver/                  # MCP client (stdio/sse/streamable_http) + DocsPort/GmailPort
│   ├── api/                      # FastAPI backend + background job runner for Render
│   └── cli.py                    # End-to-end orchestrator (--dry-run, --from-export, --deliver-only)
├── frontend/                     # Next.js + Tailwind executive insights dashboard for Vercel
├── tests/
│   ├── fixtures/                 # Anonymized sample Play Store & App Store exports
│   ├── test_sanitize.py          # PII patterns (email, phone, UPI, PAN), date windowing
│   ├── test_verify.py            # Verbatim quote rejection, 250-word limit, <=5 theme cap
│   ├── test_pipeline_dry_run.py  # End-to-end deterministic run with mocked LLM & MCP ports
│   ├── test_deliver.py           # MCP adapters, partial recovery & CLI dry-run/deliver-only
│   ├── test_audit.py             # Phase 6 programmatic 8-gate compliance audit
│   └── test_api.py               # FastAPI endpoints, background jobs & upload tests
└── artifacts/                    # Gitignored run outputs (pulse.md, receipt.json)
```

---

## 7. Verification Strategy

1. **Unit Tests (Zero External Calls):**
   - PII scrubber catches Indian phone numbers, emails, UPI handles, and account/PAN patterns without corrupting normal financial terms (`SIP`, `IPO`, `NAV`, `₹500`).
   - Verifier rejects paraphrased quotes, notes `> 250` words, and theme lists `> 5`.
2. **Offline Dry-Run Integration Test:**
   - Run the full pipeline against a fixture export of public Groww reviews using `--dry-run`, confirming a valid `VerifiedPulse` JSON + `<= 250`-word markdown note is produced.
3. **Live MCP Smoke Test:**
   - Connect to the environment's configured Google Docs and Gmail MCP servers, verify `DocsPort.create_or_update` returns a readable `doc_url`, and verify `GmailPort.create_draft` creates a draft containing both the note and `doc_url` without sending.
