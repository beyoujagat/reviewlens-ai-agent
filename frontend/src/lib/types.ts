export type StoreType = "play_store" | "app_store";
export type AudienceType = "Product/Growth" | "Support" | "Leadership";
export type DeliveryStatus = "dry_run" | "partial" | "delivered";
export type JobState = "queued" | "running" | "completed" | "failed";

export interface ThemeSummary {
  theme_id: string;
  label: string;
  review_count: number;
  share_pct: number;
  avg_rating: number;
  summary: string;
  sample_review_ids: string[];
}

export interface QuoteCandidate {
  review_id: string;
  store: StoreType;
  rating: number;
  verbatim_text: string;
}

export interface ActionIdea {
  theme_id: string;
  audience: AudienceType;
  action: string;
}

export interface VerifiedPulse {
  window_start: string;
  window_end: string;
  total_reviews_analyzed: number;
  avg_rating: number;
  all_themes: ThemeSummary[];
  top_themes: ThemeSummary[];
  quotes: QuoteCandidate[];
  action_ideas: ActionIdea[];
  rendered_note: string;
  word_count: number;
}

export interface DeliveryReceipt {
  run_id: string;
  executed_at: string;
  doc_id: string | null;
  doc_url: string | null;
  gmail_draft_id: string | null;
  dry_run: boolean;
  status: DeliveryStatus;
}

export interface AuditCheck {
  gate_id: string;
  description: string;
  passed: boolean;
  detail: string;
}

export interface AuditReport {
  run_id: string;
  passed: boolean;
  checks: AuditCheck[];
}

export interface RunSummaryItem {
  run_id: string;
  window_start: string;
  window_end: string;
  total_reviews_analyzed: number;
  avg_rating: number;
  word_count: number;
  status: DeliveryStatus;
  dry_run: boolean;
  executed_at: string | null;
  doc_url: string | null;
  gmail_draft_id: string | null;
  top_themes: ThemeSummary[];
}

export interface RunDetailResponse {
  run_id: string;
  pulse: VerifiedPulse;
  themes: {
    window_start?: string;
    window_end?: string;
    total_reviews_analyzed?: number;
    avg_rating?: number;
    all_themes: ThemeSummary[];
  };
  receipt: DeliveryReceipt | null;
  doc_preview: string;
  audit: AuditReport;
}

export interface ConfigSummaryResponse {
  product_name: string;
  play_store_id: string;
  app_store_id: string;
  window_weeks: number;
  max_themes: number;
  top_themes: number;
  max_words: number;
  llm_provider: string;
  llm_model: string;
  mcp_configured: boolean;
  recipient_configured: boolean;
}

export interface HealthResponse {
  status: "ok";
  product: string;
  model: string;
  groq_configured: boolean;
  mcp_configured: boolean;
  recipient_configured: boolean;
}

export interface JobStatusResponse {
  job_id: string;
  status: JobState;
  stage: string;
  created_at: string;
  updated_at: string;
  run_id: string | null;
  error: string | null;
  result: RunDetailResponse | null;
}
