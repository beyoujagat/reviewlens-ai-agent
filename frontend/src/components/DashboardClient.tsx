"use client";

import React, { useCallback, useEffect, useState } from "react";
import {
  Activity,
  BarChart3,
  Calendar,
  CheckCircle2,
  ExternalLink,
  FileText,
  Loader2,
  Mail,
  Plus,
  RefreshCw,
  Send,
  ShieldCheck,
  Sparkles,
  Star,
} from "lucide-react";
import { CompliancePanel } from "@/components/CompliancePanel";
import { GenerateModal } from "@/components/GenerateModal";
import { ThemeShareDonut, ThemeVolumeChart } from "@/components/ThemeCharts";
import { VoicesAndActions } from "@/components/VoicesAndActions";
import type {
  ConfigSummaryResponse,
  DeliveryStatus,
  RunDetailResponse,
  RunSummaryItem,
} from "@/lib/types";

const STATUS_BADGE: Record<DeliveryStatus, { label: string; cls: string }> = {
  delivered: {
    label: "Delivered",
    cls: "bg-emerald-50 text-emerald-700 border-emerald-200",
  },
  partial: {
    label: "Partial (Docs Ready)",
    cls: "bg-amber-50 text-amber-700 border-amber-200",
  },
  dry_run: {
    label: "Preview (Dry Run)",
    cls: "bg-slate-100 text-slate-700 border-slate-200",
  },
};

export function DashboardClient() {
  const [config, setConfig] = useState<ConfigSummaryResponse | null>(null);
  const [runs, setRuns] = useState<RunSummaryItem[]>([]);
  const [selectedRun, setSelectedRun] = useState<RunDetailResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [delivering, setDelivering] = useState(false);
  const [modalOpen, setModalOpen] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadRunDetail = useCallback(async (runId: string) => {
    const res = await fetch(`/api/backend/api/runs/${encodeURIComponent(runId)}`, {
      cache: "no-store",
    });
    if (!res.ok) {
      const errBody = await res.json().catch(() => ({}));
      throw new Error(errBody.detail || `Failed to load run ${runId}`);
    }
    const detail: RunDetailResponse = await res.json();
    setSelectedRun(detail);
  }, []);

  const refreshAll = useCallback(
    async (preferredRunId?: string) => {
      setLoading(true);
      setError(null);
      try {
        const [cfgRes, runsRes] = await Promise.all([
          fetch("/api/backend/api/config", { cache: "no-store" }),
          fetch("/api/backend/api/runs", { cache: "no-store" }),
        ]);

        if (!cfgRes.ok) {
          const errBody = await cfgRes.json().catch(() => ({}));
          throw new Error(errBody.detail || "Unable to reach ReviewLens backend.");
        }
        if (!runsRes.ok) {
          const errBody = await runsRes.json().catch(() => ({}));
          throw new Error(errBody.detail || "Unable to load pulse history.");
        }

        const cfgData: ConfigSummaryResponse = await cfgRes.json();
        const runsData: RunSummaryItem[] = await runsRes.json();
        setConfig(cfgData);
        setRuns(runsData);

        const targetId = preferredRunId || runsData[0]?.run_id;
        if (targetId) {
          await loadRunDetail(targetId);
        } else {
          setSelectedRun(null);
        }
      } catch (err) {
        setError(
          err instanceof Error
            ? err.message
            : "Backend unavailable. If hosted on Render free tier, wait a few seconds and retry.",
        );
      } finally {
        setLoading(false);
      }
    },
    [loadRunDetail],
  );

  useEffect(() => {
    void refreshAll();
  }, [refreshAll]);

  const handleDeliver = async () => {
    if (!selectedRun) return;
    setDelivering(true);
    setError(null);
    try {
      const res = await fetch(
        `/api/backend/api/runs/${encodeURIComponent(selectedRun.run_id)}/deliver`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            force: selectedRun.receipt?.status === "delivered",
          }),
        },
      );
      const body = await res.json();
      if (!res.ok) {
        throw new Error(body.detail || "Delivery to Google Docs & Gmail failed.");
      }
      setSelectedRun(body);
      await refreshAll(body.run_id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Delivery failed.");
    } finally {
      setDelivering(false);
    }
  };

  const handleJobCompleted = async (detail: RunDetailResponse) => {
    setSelectedRun(detail);
    await refreshAll(detail.run_id);
  };

  const activeThemes =
    selectedRun?.themes?.all_themes && selectedRun.themes.all_themes.length > 0
      ? selectedRun.themes.all_themes
      : selectedRun?.pulse.all_themes || [];
  const topThemeIds = new Set(selectedRun?.pulse.top_themes.map((t) => t.theme_id) || []);
  const passedGates =
    selectedRun?.audit.checks.filter((c) => c.passed).length ?? 0;
  const totalGates = selectedRun?.audit.checks.length ?? 0;
  const statusInfo = selectedRun?.receipt
    ? STATUS_BADGE[selectedRun.receipt.status]
    : STATUS_BADGE.dry_run;
  const wordPct = selectedRun
    ? Math.min(100, Math.round((selectedRun.pulse.word_count / 250) * 100))
    : 0;

  return (
    <div className="min-h-screen bg-[#F5F7FB] text-slate-900 lg:flex">
      {/* Left Executive Sidebar */}
      <aside className="flex w-full flex-col justify-between border-b border-[#E5E9F2] bg-white p-5 lg:min-h-screen lg:w-72 lg:shrink-0 lg:border-r lg:border-b-0">
        <div>
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2.5">
              <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-[#00B386] text-white shadow-sm">
                <BarChart3 className="h-5 w-5" />
              </div>
              <div>
                <div className="text-sm font-bold tracking-tight text-slate-900">
                  ReviewLens AI
                </div>
                <div className="text-[11px] font-medium text-slate-500">
                  {config?.product_name || "Groww"} · Executive BI
                </div>
              </div>
            </div>
          </div>

          <button
            type="button"
            onClick={() => setModalOpen(true)}
            className="mt-5 flex w-full items-center justify-center gap-2 rounded-xl bg-[#00B386] px-4 py-2.5 text-xs font-semibold text-white shadow-sm transition-colors hover:bg-[#00916D]"
          >
            <Plus className="h-4 w-4" />
            Generate Weekly Pulse
          </button>

          <div className="mt-7">
            <div className="mb-2.5 flex items-center justify-between px-1">
              <span className="text-[11px] font-bold uppercase tracking-wider text-slate-400">
                Pulse History ({runs.length})
              </span>
              <button
                type="button"
                onClick={() => void refreshAll(selectedRun?.run_id)}
                className="rounded-md p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-600"
                title="Refresh runs"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
              </button>
            </div>

            {runs.length === 0 ? (
              <div className="rounded-xl border border-dashed border-slate-200 bg-slate-50 p-4 text-center text-xs text-slate-500">
                No pulses saved yet. Generate your first Groww pulse above.
              </div>
            ) : (
              <div className="max-h-96 space-y-1.5 overflow-y-auto pr-1">
                {runs.map((item) => {
                  const isActive = selectedRun?.run_id === item.run_id;
                  const badge = STATUS_BADGE[item.status];
                  return (
                    <button
                      key={item.run_id}
                      type="button"
                      onClick={() => void loadRunDetail(item.run_id)}
                      className={`w-full rounded-xl border p-3 text-left transition-all ${
                        isActive
                          ? "border-emerald-500 bg-emerald-50/60 shadow-xs"
                          : "border-transparent bg-slate-50/70 hover:border-slate-200 hover:bg-slate-50"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-xs font-bold text-slate-900">
                          {item.window_end}
                        </span>
                        <span
                          className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold ${badge.cls}`}
                        >
                          {item.status === "delivered" ? "Delivered" : "Preview"}
                        </span>
                      </div>
                      <div className="mt-1 flex items-center justify-between text-[11px] text-slate-500">
                        <span>{item.total_reviews_analyzed} reviews</span>
                        <span>
                          {item.avg_rating.toFixed(1)}★ · {item.word_count}w
                        </span>
                      </div>
                    </button>
                  );
                })}
              </div>
            )}
          </div>
        </div>

        {/* System Connections Footer */}
        <div className="mt-6 rounded-xl border border-slate-100 bg-slate-50 p-3.5 text-xs">
          <div className="mb-2 text-[11px] font-bold uppercase tracking-wider text-slate-400">
            Connected Integrations
          </div>
          <div className="space-y-1.5">
            <div className="flex items-center justify-between">
              <span className="text-slate-600">AI Model</span>
              <span className="font-mono-code text-[11px] font-semibold text-slate-800">
                {config?.llm_model || "gpt-oss-120b"}
              </span>
            </div>
            <div className="flex items-center justify-between">
              <span className="text-slate-600">Google Docs &amp; Gmail MCP</span>
              <span
                className={`font-semibold ${
                  config?.mcp_configured ? "text-emerald-600" : "text-amber-600"
                }`}
              >
                {config?.mcp_configured ? "Connected" : "Unconfigured"}
              </span>
            </div>
            <div className="flex items-center justify-between">
              <span className="text-slate-600">Draft Recipient</span>
              <span
                className={`font-semibold ${
                  config?.recipient_configured ? "text-emerald-600" : "text-amber-600"
                }`}
              >
                {config?.recipient_configured ? "Configured" : "Default"}
              </span>
            </div>
          </div>
        </div>
      </aside>

      {/* Main Executive Workspace */}
      <main className="flex-1 p-5 sm:p-8">
        <div className="mx-auto max-w-6xl space-y-6">
          {/* Header Bar */}
          <header className="flex flex-wrap items-center justify-between gap-4 rounded-2xl border border-[#E5E9F2] bg-white px-6 py-4 shadow-[0_1px_3px_rgba(15,23,42,0.04)]">
            <div>
              <div className="flex flex-wrap items-center gap-2.5">
                <h1 className="text-xl font-bold tracking-tight text-slate-900">
                  {config?.product_name || "Groww"} Weekly Review Pulse
                </h1>
                {selectedRun && (
                  <span
                    className={`rounded-full border px-2.5 py-0.5 text-xs font-semibold ${statusInfo.cls}`}
                  >
                    {statusInfo.label}
                  </span>
                )}
              </div>
              {selectedRun ? (
                <div className="mt-1 flex flex-wrap items-center gap-3 text-xs text-slate-500">
                  <span className="inline-flex items-center gap-1">
                    <Calendar className="h-3.5 w-3.5" />
                    {selectedRun.pulse.window_start} to {selectedRun.pulse.window_end}
                  </span>
                  <span className="font-mono-code text-[11px] text-slate-400">
                    Run {selectedRun.run_id}
                  </span>
                </div>
              ) : (
                <p className="mt-1 text-xs text-slate-500">
                  Executive feedback intelligence across Google Play &amp; App Store
                </p>
              )}
            </div>

            <div className="flex flex-wrap items-center gap-2.5">
              {selectedRun?.receipt?.doc_url && (
                <a
                  href={selectedRun.receipt.doc_url}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-4 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50"
                >
                  <FileText className="h-3.5 w-3.5 text-emerald-600" />
                  Open Google Doc
                  <ExternalLink className="h-3.5 w-3.5 text-slate-400" />
                </a>
              )}

              {selectedRun && (
                <button
                  type="button"
                  onClick={handleDeliver}
                  disabled={delivering}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-slate-900 px-4 py-2 text-xs font-semibold text-white shadow-sm hover:bg-slate-800 disabled:opacity-50"
                >
                  {delivering ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Send className="h-3.5 w-3.5" />
                  )}
                  {selectedRun.receipt?.status === "delivered"
                    ? "Re-Publish to Docs & Gmail"
                    : "Publish to Docs & Gmail Draft"}
                </button>
              )}
            </div>
          </header>

          {error && (
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-rose-200 bg-rose-50 px-5 py-3.5 text-xs font-medium text-rose-800">
              <span>{error}</span>
              <button
                type="button"
                onClick={() => void refreshAll(selectedRun?.run_id)}
                className="rounded-lg bg-rose-700 px-3 py-1.5 text-xs font-semibold text-white hover:bg-rose-800"
              >
                Retry
              </button>
            </div>
          )}

          {loading && !selectedRun ? (
            <div className="flex h-72 flex-col items-center justify-center rounded-2xl border border-[#E5E9F2] bg-white">
              <Loader2 className="h-7 w-7 animate-spin text-[#00B386]" />
              <p className="mt-3 text-sm font-medium text-slate-600">
                Loading executive dashboard…
              </p>
            </div>
          ) : !selectedRun ? (
            <div className="flex flex-col items-center justify-center rounded-2xl border border-dashed border-slate-300 bg-white p-12 text-center">
              <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-emerald-50 text-emerald-600">
                <Sparkles className="h-6 w-6" />
              </div>
              <h2 className="mt-4 text-lg font-bold text-slate-900">
                Ready to generate your first Groww pulse
              </h2>
              <p className="mt-1 max-w-md text-sm text-slate-500">
                Pull live Google Play and App Store reviews or upload an export to
                produce a verified, PII-free executive brief.
              </p>
              <button
                type="button"
                onClick={() => setModalOpen(true)}
                className="mt-5 inline-flex items-center gap-2 rounded-xl bg-[#00B386] px-5 py-2.5 text-xs font-semibold text-white hover:bg-[#00916D]"
              >
                <Plus className="h-4 w-4" />
                Generate Weekly Pulse
              </button>
            </div>
          ) : (
            <>
              {/* 4 Executive KPI Cards */}
              <section className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
                <div className="rounded-2xl border border-[#E5E9F2] bg-white p-5 shadow-[0_1px_3px_rgba(15,23,42,0.04)]">
                  <div className="flex items-center justify-between text-xs font-semibold text-slate-500">
                    <span>Reviews Analyzed</span>
                    <Activity className="h-4 w-4 text-emerald-600" />
                  </div>
                  <div className="mt-2.5 text-3xl font-bold tracking-tight text-slate-900">
                    {selectedRun.pulse.total_reviews_analyzed}
                  </div>
                  <div className="mt-1 text-xs text-slate-500">
                    Across {activeThemes.length} clustered themes
                  </div>
                </div>

                <div className="rounded-2xl border border-[#E5E9F2] bg-white p-5 shadow-[0_1px_3px_rgba(15,23,42,0.04)]">
                  <div className="flex items-center justify-between text-xs font-semibold text-slate-500">
                    <span>Average Store Rating</span>
                    <Star className="h-4 w-4 fill-amber-400 text-amber-400" />
                  </div>
                  <div className="mt-2.5 flex items-baseline gap-1.5">
                    <span className="text-3xl font-bold tracking-tight text-slate-900">
                      {selectedRun.pulse.avg_rating.toFixed(1)}
                    </span>
                    <span className="text-sm font-semibold text-slate-400">/ 5.0★</span>
                  </div>
                  <div className="mt-2.5 h-1.5 w-full overflow-hidden rounded-full bg-slate-100">
                    <div
                      className="h-full rounded-full bg-amber-400"
                      style={{
                        width: `${(selectedRun.pulse.avg_rating / 5) * 100}%`,
                      }}
                    />
                  </div>
                </div>

                <div className="rounded-2xl border border-[#E5E9F2] bg-white p-5 shadow-[0_1px_3px_rgba(15,23,42,0.04)]">
                  <div className="flex items-center justify-between text-xs font-semibold text-slate-500">
                    <span>One-Page Word Budget</span>
                    <FileText className="h-4 w-4 text-indigo-500" />
                  </div>
                  <div className="mt-2.5 flex items-baseline gap-1.5">
                    <span className="text-3xl font-bold tracking-tight text-slate-900">
                      {selectedRun.pulse.word_count}
                    </span>
                    <span className="text-sm font-semibold text-slate-400">
                      / 250 words
                    </span>
                  </div>
                  <div className="mt-2.5 h-1.5 w-full overflow-hidden rounded-full bg-slate-100">
                    <div
                      className="h-full rounded-full bg-[#00B386]"
                      style={{ width: `${wordPct}%` }}
                    />
                  </div>
                </div>

                <div className="rounded-2xl border border-[#E5E9F2] bg-white p-5 shadow-[0_1px_3px_rgba(15,23,42,0.04)]">
                  <div className="flex items-center justify-between text-xs font-semibold text-slate-500">
                    <span>Privacy &amp; Audit Gates</span>
                    <ShieldCheck className="h-4 w-4 text-emerald-600" />
                  </div>
                  <div className="mt-2.5 flex items-center gap-2">
                    <span className="text-3xl font-bold tracking-tight text-slate-900">
                      {passedGates}/{totalGates}
                    </span>
                    {selectedRun.audit.passed && (
                      <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-semibold text-emerald-700">
                        <CheckCircle2 className="h-3 w-3" />0 PII
                      </span>
                    )}
                  </div>
                  <div className="mt-1 flex items-center gap-1.5 text-xs text-slate-500">
                    <Mail className="h-3.5 w-3.5 text-slate-400" />
                    {selectedRun.receipt?.gmail_draft_id
                      ? "Draft ready in Gmail"
                      : "Draft pending publish"}
                  </div>
                </div>
              </section>

              {/* Charts Row */}
              <section className="grid grid-cols-1 gap-6 lg:grid-cols-12">
                <div className="lg:col-span-7">
                  <ThemeVolumeChart
                    allThemes={activeThemes}
                    topThemeIds={topThemeIds}
                  />
                </div>
                <div className="lg:col-span-5">
                  <ThemeShareDonut
                    allThemes={activeThemes}
                    totalReviews={selectedRun.pulse.total_reviews_analyzed}
                  />
                </div>
              </section>

              {/* Quotes & Next Actions Row */}
              <VoicesAndActions
                quotes={selectedRun.pulse.quotes}
                actions={selectedRun.pulse.action_ideas}
                themes={activeThemes}
              />

              {/* Google Doc Preview & Audit Panel */}
              <CompliancePanel run={selectedRun} />
            </>
          )}
        </div>
      </main>

      <GenerateModal
        open={modalOpen}
        onClose={() => setModalOpen(false)}
        onCompleted={handleJobCompleted}
      />
    </div>
  );
}
