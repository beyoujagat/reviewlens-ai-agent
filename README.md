# ReviewLens AI Agent (Groww)

**Turn 8–12 weeks of public Groww app store reviews into a verified, privacy-safe, one-page weekly pulse — explored in an Executive Insights Dashboard, published to Google Docs, and saved as a ready-to-review Gmail draft.**

ReviewLens gathers public Google Play and Apple App Store feedback for **Groww**, strips out all personal and financial details, groups feedback into clear product themes, checks that every quote is word-for-word real and fits on a single page, and delivers the final report directly to your web dashboard, Google Docs, and Gmail Drafts.

---

## What You Get Every Week

| Deliverable | What it includes |
| :--- | :--- |
| **Executive Dashboard** | Interactive web UI with theme volume charts, cluster donut chart, run history, and live audit gate status |
| **Top 3 Themes** | The 3 biggest topics users talk about (picked from at most 5 clustered themes) with exact review counts, share %, and average star rating |
| **3 Real User Quotes** | Word-for-word snippets taken directly from public reviews — never paraphrased or invented |
| **3 Action Ideas** | Concrete next steps mapped to **Product / Growth**, **Support**, and **Leadership** |
| **Structured Google Doc** | A formatted weekly pulse document with aligned tables and volume bar charts created automatically via MCP |
| **Gmail Draft** | A draft email addressed to you (or your alias) containing the `≤ 250`-word pulse and Google Doc link — **never sent automatically** |

---

## Example Weekly Pulse (Live Groww Run)

Below is a real verified weekly pulse generated from **289 live Groww reviews** across Google Play & App Store (**162 / 250 words**):

> **Groww Weekly Review Pulse (2026-09-13 to 2026-12-06)**
> **Sample:** 289 reviews · **Avg:** 3.6★
>
> **Top 3 Themes**
> 1. **App UI/UX & Stability** (182, 63%, 4.2★): Users praise intuitive design and speed, but request system‑linked dark mode.
> 2. **Feature Requests & Product Enhancements** (42, 15%, 4.0★): Customers seek iPad‑optimized UI, watchlists for US stocks, and advanced chart tools.
> 3. **Payments & Transaction Processing** (35, 12%, 1.9★): Frequent complaints about delayed withdrawals, high fees, and frozen funds erode trust.
>
> **User Voices**
> - *"awesome, very easy to understand everything in the app"* — Play Store, 5★
> - *"still not optimized for the iPad. Please provide a proper iPad layout"* — App Store, 2★
> - *"apke paise frozen kar denge aap paise apni withdrawal nahi kar"* — Play Store, 1★
>
> **Next Actions**
> - **[Product/Growth]** Implement system‑linked dark mode toggle to match device theme
> - **[Product/Growth]** Design native iPad layout with full‑screen support
> - **[Leadership]** Review and reduce F&O brokerage fees to improve competitiveness

---

## Who This Helps

| Team | How they use the weekly pulse |
| :--- | :--- |
| **Product / Growth** | Prioritize bug fixes and product improvements backed by real user volume and ratings |
| **Support** | Spot emerging payment, KYC, or payout pain points and align customer messaging |
| **Leadership** | Get a quick one-page product health snapshot without reading hundreds of raw reviews |

---

## Built-In Privacy & Quality Guardrails

Every weekly pulse must pass all **8 automated checks** before it is allowed to be published:

- **Public reviews only** — Uses public Google Play (`com.nextbillion.groww`) and Apple App Store (`1404871703`) reviews from the last **8–12 weeks**. No store login is ever required.
- **Zero personal or financial PII** — Automatically removes reviewer names, device details, emails, phone numbers, UPI IDs, PAN numbers, links, social handles, and long account/order numbers while keeping normal investing terms (`₹1,500`, `SIP`, `IPO`, `T+1`, `NSE/BSE`) intact.
- **No invented numbers or quotes** — Theme counts and star averages are calculated directly from the data, and every quote is verified word-for-word against the original review.
- **One-page discipline** — Enforces `≤ 250` words and `≤ 5` themes on every pulse.
- **Draft-only email safety** — Gmail integration only creates a draft for human review; it never sends an email on its own.

---

## How It Works

```text
Public Reviews (Play Store & App Store)
   │
   ▼  1. Keep only the last 8–12 weeks & drop reviewer identity fields
Clean & Deduplicated Feedback
   │
   ▼  2. Redact emails, phones, UPI IDs, PANs & account numbers
Privacy-Safe Reviews
   │
   ▼  3. AI clusters ≤ 5 themes, selects 3 quotes & drafts 3 actions
Draft Weekly Pulse
   │
   ▼  4. Automated checks: ≤ 5 themes · exact quotes · 0 PII · ≤ 250 words
Verified Weekly Pulse
   │
   ├──▶ Web Dashboard (Vercel + Render) ──▶ Charts, Audit Gates & History
   ├──▶ Google Docs (via MCP)           ──▶ Structured Weekly Pulse Document
   └──▶ Gmail (via MCP)                 ──▶ Ready-to-Review Draft Email
```

---

## Cloud Deployment (GitHub → Render & Vercel)

Once connected to your GitHub repository, every push automatically updates both deployments:

| Layer | Hosting | Root / Config | Required Secrets (in host dashboard) |
| :--- | :--- | :--- | :--- |
| **Backend API** | **Render** | Repository root (`render.yaml`) | `GROQ_API_KEY`, `REVIEWLENS_RECIPIENT_ALIAS`, `MCP_SERVER_URL`, `MCP_AUTH_TOKEN`, `GOOGLE_DRIVE_FOLDER_ID` |
| **Web Dashboard** | **Vercel** | `frontend` directory | `BACKEND_API_URL` *(your Render URL)*, optional `REVIEWLENS_API_KEY` |

---

## What Can Be Customized

| Setting | Default | Description |
| :--- | :--- | :--- |
| **Review Window** | `12 weeks` | Configurable anywhere between **8 and 12 weeks** |
| **Theme Limit** | `5 max` (`Top 3` shown) | Caps clustering complexity so the note stays focused |
| **Word Budget** | `250 words` | Hard upper limit to keep every pulse strictly one page |
| **Recipient Email** | Your alias | Set privately in `.env` or Render environment variables |
| **AI Model** | `openai/gpt-oss-120b` (Groq) | API key stays private in `.env` or Render environment variables |
| **Google Docs & Gmail** | MCP Connectors | Connected over Streamable HTTP / stdio / SSE via MCP |

---

## Project Documents

- [Problem Statement](docs/problemStatement.md) — Goals, deliverables, and rules
- [Architecture](docs/architecture.md) — End-to-end system design
- [Edge Cases](docs/edge-case.md) — How privacy, duplicate, and verification edge cases are handled
- [Evaluation Rubric](docs/eval.md) — Automated gates and quality checklist
- [Implementation Plan](docs/implementation-plan.md) — Phase-by-phase build log
