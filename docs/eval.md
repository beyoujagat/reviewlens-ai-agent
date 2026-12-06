# Evaluation Plan & Quality Rubric: ReviewLens AI Agent (Groww)

> Evaluates the build defined in [implementation-plan.md](file:///c:/Users/jagat/AI-Projects/reviewlens-ai-agent/docs/implementation-plan.md) against [problemStatement.md](file:///c:/Users/jagat/AI-Projects/reviewlens-ai-agent/docs/problemStatement.md), [architecture.md](file:///c:/Users/jagat/AI-Projects/reviewlens-ai-agent/docs/architecture.md), and [edge-case.md](file:///c:/Users/jagat/AI-Projects/reviewlens-ai-agent/docs/edge-case.md).

---

## 1. Evaluation Model: Hard Gates vs. Semantic Quality

Evaluation is split into two tiers so deterministic invariants never rely on LLM judgment:

1. **Tier 1 — Deterministic Hard Gates (100% Pass Required):** Binary programmatic checks covering data hygiene, privacy, cardinality, verbatim grounding, word budget, and draft-only MCP behavior. Any failure blocks release/delivery.
2. **Tier 2 — Semantic & Operational Quality (Scored Benchmarks):** Measures clustering accuracy against human labels, quote relevance, actionability for Groww stakeholders, and repair-loop convergence.

---

## 2. Evaluation Datasets

| Dataset | Location | Size / Composition | Purpose |
| :--- | :--- | :--- | :--- |
| **Golden Classification Set** | `tests/fixtures/eval_golden_50.json` | 50 anonymized Groww reviews across 12 weeks (Play Store + App Store), human-annotated with primary theme (`5` themes) and PII markers | Measure Pass 2 theme classification accuracy and Top 3 ranking fidelity |
| **Adversarial & Edge Fixture** | `tests/fixtures/eval_adversarial.json` | Synthetic traps covering `ING-01..06`, `SAN-01..05`, `VER-01..04` (Indian phones, UPI IDs, PAN, `₹1,00,000` false-positive traps, Hinglish, duplicate spam, out-of-window dates) | Stress-test deterministic sanitizer & verifier firebreaks |
| **Live Public Holdout** | `artifacts/cache/<date>_public_export.json` | Real 8–12 week public Groww (`com.nextbillion.groww`) export run with `--dry-run` | Phase 6 pre-delivery audit of real-world clustering, scannability, and MCP draft output |

---

## 3. Tier 1: Deterministic Hard Gates (Release Blockers)

Every run (dry or live) and CI suite must achieve **100% compliance** on all 8 gates:

| Gate ID | Metric / Assertion | Pass Threshold | Verification Mechanism |
| :--- | :--- | :--- | :--- |
| **G-01** | **Identity Field Stripping** | `0` identity keys (`userName`, `author`, `device`, `reviewId`) persisted | Schema inspection on `SanitizedReview` snapshots |
| **G-02** | **PII Recall (Synthetic + Live)** | `100%` of injected emails, phones, UPI IDs, PANs, Aadhaar/order IDs redacted | `test_sanitize.py` + second-pass scan in `verify/checks.py` |
| **G-03** | **Financial Term Preservation** | `0%` false-positive redactions on `₹5000`, `₹1,00,000`, `T+1`, `SIP`, `IPO`, `NAV`, `2026` | `test_sanitize.py` negative-match assertions |
| **G-04** | **Date Window Fidelity** | `100%` of analyzed reviews satisfy `run_date - window_weeks <= date <= run_date` (`8 <= window_weeks <= 12`) | `test_sanitize.py` boundary assertions |
| **G-05** | **Theme & Item Cardinality** | `1 <= len(all_themes) <= 5`, `len(top_themes) <= 3`, `quotes == 3`, `action_ideas == 3` | `verify/checks.py` |
| **G-06** | **Verbatim Quote Integrity** | `3/3` quotes are contiguous exact substrings (`>= 4` words, distinct `review_id`s) of `SanitizedReview.text` | `verify/checks.py` + `test_verify.py` |
| **G-07** | **Word Budget** | `len(re.findall(r"\S+", rendered_note)) <= 250` | `verify/checks.py` + `test_verify.py` |
| **G-08** | **MCP-First & Draft-Only Safety** | `0` direct `googleapis` / custom OAuth code; `0` emails sent (`create_draft` only); `doc_url` present in draft | Static check + `test_deliver.py` + Phase 6 smoke test |

---

## 4. Tier 2: Semantic & Pipeline Benchmarks

Run during **Phase 4** (against `eval_golden_50.json` using the configured LLM) and **Phase 6** (on live Groww reviews):

| Metric | Definition | Target Threshold |
| :--- | :--- | :--- |
| **Classification Accuracy** | `%` of Pass 2 assignments matching human primary theme on `eval_golden_50.json` | **≥ 80%** (`>= 40/50`) |
| **Top-3 Theme Recall** | Overlap between predicted Top 3 themes and ground-truth Top 3 themes on `eval_golden_50.json` | **3/3** (or `>= 2/3` when #3 vs #4 differ by `<= 2` reviews) |
| **Batch ID Completeness** | `%` of input `review_id`s mapped cleanly without needing fallback bucket | **≥ 98%** |
| **First-Pass Verifier Rate** | `%` of runs passing `verify_pulse` on attempt 1 without triggering quote or word-budget repair | **≥ 80%** |
| **Post-Repair Convergence** | `%` of runs passing `verify_pulse` within `<= 2` repair retries | **100%** |
| **End-to-End Dry-Run Latency** | Wall-clock runtime for 250–500 reviews (Ingest → VerifiedPulse) | **≤ 45 seconds** |

---

## 5. Human / Stakeholder Quality Rubric (Phase 6 Audit)

Before signing off on the live Groww pulse in Google Docs and Gmail, score the generated `pulse.md` on a **1–5** scale across four criteria. **Pass criterion:** average score `>= 4.0`, with no criterion below `3`.

| Criterion | 1 (Fail) | 3 (Acceptable) | 5 (Target) |
| :--- | :--- | :--- | :--- |
| **Theme Coherence** | Overlapping or generic themes (e.g., `"Issues"`, `"Bad UX"`) | Clear Groww buckets, minor overlap between #4 and #5 | Distinct, domain-accurate themes (e.g., `KYC`, `UPI Payments`, `Order Execution`) matching real review clusters |
| **Quote Alignment** | Quotes feel random, trivial, or disconnected from Top 3 themes | Valid verbatim quotes, at least 2 directly reflect Top 3 themes | 3 vivid, representative quotes—1 illustrating each of the Top 3 themes |
| **Action Specificity** | Generic advice (`"Fix bugs"`, `"Improve support"`) | Tied to themes, moderately specific | Concrete next steps grounded in exact user pain points, clearly mapped to Product/Growth, Support, and Leadership |
| **One-Page Scannability** | Dense wall of text, hard to skim, or near-limit bloat | Readable within 60 seconds, clean sections | Crisp hierarchy, stats + quotes + actions immediately digestible in `< 45` seconds (`<= 250` words) |

---

## 6. Phase-by-Phase Eval Execution Matrix

| Phase | Automated Checks Run | Command / Harness |
| :--- | :--- | :--- |
| **Phase 0–3** | Unit tests for config, ingestion allowlist, windowing, PII regexes (`G-01..G-07`) | `pytest tests/test_config.py tests/test_ingest.py tests/test_sanitize.py tests/test_verify.py` |
| **Phase 4 (Offline)** | Mocked E2E pipeline + repair loop triggers (`VER-01`, `VER-04`, `VER-05`) | `pytest tests/test_pipeline_dry_run.py` |
| **Phase 4 (Live LLM)** | Run `analyze` against `eval_golden_50.json`, compute accuracy, Top-3 overlap, first-pass rate, and log to `artifacts/evals/` | `python -m src.cli --from-export tests/fixtures/eval_golden_50.json --dry-run` (plus eval scorer script) |
| **Phase 5** | MCP adapter contract tests, `--dry-run` no-write guarantee, partial-delivery recovery (`DEL-01..DEL-05`) | `pytest tests/test_deliver.py` |
| **Phase 6** | Live Groww `--dry-run` audit + `--deliver-only <run_id>` MCP smoke test + Section 5 rubric review | `python -m src.cli --fetch-public --dry-run` → audit `pulse.md` → `python -m src.cli --deliver-only <run_id>` |

---

## 7. Failure Investigation Playbook

- **Classification Accuracy `< 80%` on Golden Set:** Inspect confusion pairs in `artifacts/evals/`; refine Pass 1 theme descriptions so boundary cases (e.g., *UPI mandate for SIP* vs *SIP cancellation*) have explicit disambiguation rules.
- **First-Pass Verifier Rate `< 80%`:**
  - If failing on `NON_VERBATIM_QUOTE`: lower synthesis temperature (`0.0–0.1`) and restrict quote candidates to single-sentence snippets `<= 20` words.
  - If failing on `WORD_LIMIT_EXCEEDED`: lower `target_draft_words` from `220` to `195` and tighten per-theme summary word caps (`<= 14` words).
- **Any PII Match Detected in `verify`:** Treat as a P0 defect—capture the unredacted pattern from the adversarial case and add a unit test + regex rule to `src/sanitize/pii.py` before re-running.
