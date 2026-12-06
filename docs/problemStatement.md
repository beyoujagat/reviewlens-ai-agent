# Project Context & Problem Statement: ReviewLens AI Agent (Groww)

> Source: [problemStatement.txt](file:///c:/Users/jagat/AI-Projects/reviewlens-ai-agent/docs/problemStatement.txt)

## 1. Overview & Objective

**ReviewLens AI Agent** is built for the **Groww** platform (*Groww: Stocks, Mutual Fund, IPO*). Its goal is to convert raw public mobile-store feedback into a scannable **weekly pulse** that cross-functional teams can read in minutes—capturing:

- **What users care about** (key themes)
- **What users actually said** (verbatim, anonymized quotes)
- **What to do next** (concrete action ideas)

Reviews are publicly available; the system aggregates, clusters, summarizes, and delivers insights to familiar collaboration surfaces—**Google Docs** for the written pulse and **Gmail** for a ready-to-send draft—using **MCP (Model Context Protocol)** integrations rather than custom OAuth/REST wiring.

---

## 2. Target Product

- **Platform:** Groww (*Groww Stocks, Mutual Fund, IPO*)
- **Google Play Package ID:** `com.nextbillion.groww`
- **Google Play Store URL:** https://play.google.com/store/apps/details?id=com.nextbillion.groww&hl=en_IN
- **Sources:** Publicly available Play Store and App Store review exports.

---

## 3. End-to-End Flow (Definition of Done)

1. **Ingest Reviews:** Pull recent public App Store and Play Store reviews for Groww (within compliance and privacy constraints).
2. **Cluster & Summarize:** Group reviews into a small set of themes (max 5) and distill them into a concise, one-page weekly pulse.
3. **Publish to Google Docs:** Create or update a Google Doc containing the weekly pulse where stakeholders can read it.
4. **Create Gmail Draft:** Create a draft email in Gmail addressed to yourself (or an alias) containing the pulse or a clear link/pointer to the Google Doc.

---

## 4. Deliverables

Each weekly one-page pulse must include:

| Deliverable | Requirement |
| :--- | :--- |
| **Top Themes** | Top 3 themes (selected as a subset of up to 5 clustered themes) showing what users talk about most. |
| **Real User Quotes** | 3 verbatim snippets from actual reviews (no invented wording; stripped of any PII). |
| **Action Ideas** | 3 concrete, actionable next steps grounded in the identified themes. |
| **Gmail Draft** | A draft email to yourself or an alias containing the weekly note or a clear pointer/link to it. |

---

## 5. Who This Helps (Stakeholders)

| Audience | Value / Why It Matters |
| :--- | :--- |
| **Product / Growth** | Prioritize fixes and product improvements backed by real user signals. |
| **Support** | Align support messaging and responses with what users are actually experiencing and saying. |
| **Leadership** | Get a one-page product health check without drowning in raw review volume. |

---

## 6. Functional Requirements ("What Must Be Built")

1. **Review Import (8–12 Weeks Window)**
   - Import reviews covering roughly the **last 8–12 weeks**.
   - Retain available structured fields from the export (e.g., `rating`, `title`, `text`, `date`).
2. **Theme Clustering (≤ 5 Themes)**
   - Group reviews into **at most 5 themes** tailored to Groww's domain (examples: onboarding, KYC, payments, statements, withdrawals, or other relevant product areas).
3. **Weekly One-Page Note Generation**
   - Summarize into a scannable weekly note containing:
     - **Top 3 themes** (subset of the clustered themes)
     - **3 verbatim user quotes**
     - **3 concrete action ideas**
4. **Stakeholder Delivery (Docs & Email Draft)**
   - Publish the note to **Google Docs**.
   - Create a **Gmail** draft containing the note (or link to it) addressed to yourself or an alias.

---

## 7. Integration Architecture: MCP-First (Google Docs & Gmail)

- **Requirement:** Use **MCP (Model Context Protocol)** servers or connectors provided by the environment for **Google Docs** and **Gmail** (e.g., creating/updating the pulse doc and creating the draft message).
- **Avoid Custom API Plumbing:** Do **not** implement bespoke OAuth clients or direct Google REST API client code as the primary integration path. Lean on MCP tools so authentication, HTTP transport, and tooling stay standardized.

---

## 8. Key Constraints & Guardrails

| Constraint | Rule |
| :--- | :--- |
| **Data Sourcing** | Use **public review exports only**—no scraping behind store logins and no ToS-violating automation. |
| **Theme Limits** | Maximum **5 themes** during clustering; highlight the **top 3** in the written weekly pulse. |
| **Length & Readability** | Keep the note scannable, one-page, and **≤ 250 words** where applicable. |
| **Privacy & PII** | **Zero PII** in any output or artifact—no usernames, emails, device IDs, or other identifiable reviewer data. Quotes must be anonymous and sanitized as needed. |
