"use client";

import React, { useEffect, useState } from "react";
import {
  CheckCircle2,
  Database,
  Globe,
  Loader2,
  Upload,
  X,
} from "lucide-react";
import type { JobStatusResponse, RunDetailResponse } from "@/lib/types";

type SourceTab = "public" | "upload" | "sample";

const STAGE_LABELS: Record<string, string> = {
  queued: "Queued for processing…",
  ingesting: "Fetching & scrubbing public reviews (stripping PII)…",
  analyzing: "Clustering themes & verifying verbatim quotes with Groq…",
  delivering: "Publishing structured Google Doc & saving Gmail draft…",
  completed: "Completed & verified!",
};

export function GenerateModal({
  open,
  onClose,
  onCompleted,
}: {
  open: boolean;
  onClose: () => void;
  onCompleted: (detail: RunDetailResponse) => void;
}) {
  const [source, setSource] = useState<SourceTab>("public");
  const [windowWeeks, setWindowWeeks] = useState(12);
  const [deliver, setDeliver] = useState(false);
  const [files, setFiles] = useState<FileList | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [job, setJob] = useState<JobStatusResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!job || (job.status !== "queued" && job.status !== "running")) return;

    const timer = setInterval(async () => {
      try {
        const res = await fetch(`/api/backend/api/jobs/${job.job_id}`, {
          cache: "no-store",
        });
        if (!res.ok) return;
        const next: JobStatusResponse = await res.json();
        setJob(next);
        if (next.status === "completed" && next.result) {
          clearInterval(timer);
          setSubmitting(false);
          onCompleted(next.result);
          onClose();
        } else if (next.status === "failed") {
          clearInterval(timer);
          setSubmitting(false);
          setError(next.error || "Pipeline execution failed.");
        }
      } catch {
        // Keep polling on transient hiccups
      }
    }, 1500);

    return () => clearInterval(timer);
  }, [job, onClose, onCompleted]);

  if (!open) return null;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    setJob(null);

    try {
      if (source === "upload") {
        if (!files || files.length === 0) {
          setError("Please select at least one .csv or .json review export file.");
          setSubmitting(false);
          return;
        }
        const form = new FormData();
        Array.from(files).forEach((f) => form.append("files", f));
        form.append("window_weeks", String(windowWeeks));
        form.append("deliver", String(deliver));

        const res = await fetch("/api/backend/api/runs/upload", {
          method: "POST",
          body: form,
        });
        const body = await res.json();
        if (!res.ok) {
          throw new Error(body.detail || "Upload failed.");
        }
        setSubmitting(false);
        onCompleted(body);
        onClose();
        return;
      }

      const payload = {
        source,
        window_weeks: windowWeeks,
        run_date: source === "sample" ? "2026-12-05" : null,
        play_pages: 2,
        app_pages: 3,
        deliver,
      };
      const res = await fetch("/api/backend/api/jobs/generate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const body = await res.json();
      if (!res.ok) {
        throw new Error(body.detail || "Failed to start pulse job.");
      }
      setJob(body);
    } catch (err) {
      setSubmitting(false);
      setError(err instanceof Error ? err.message : "Unexpected error.");
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4 backdrop-blur-xs">
      <div className="w-full max-w-lg rounded-2xl border border-slate-200 bg-white p-6 shadow-2xl">
        <div className="mb-5 flex items-center justify-between">
          <div>
            <h3 className="text-lg font-bold text-slate-900">
              Generate Weekly Pulse
            </h3>
            <p className="text-xs text-slate-500">
              Analyze 8–12 weeks of Groww feedback with full PII &amp; quote verification
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            disabled={submitting}
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-600 disabled:opacity-40"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        <form onSubmit={handleSubmit} className="space-y-5">
          <div>
            <label className="mb-2 block text-xs font-semibold uppercase tracking-wide text-slate-500">
              Review Source
            </label>
            <div className="grid grid-cols-3 gap-2">
              <button
                type="button"
                onClick={() => setSource("public")}
                className={`flex flex-col items-center gap-1.5 rounded-xl border p-3 text-xs font-semibold transition-all ${
                  source === "public"
                    ? "border-emerald-500 bg-emerald-50/70 text-emerald-800"
                    : "border-slate-200 bg-white text-slate-600 hover:bg-slate-50"
                }`}
              >
                <Globe className="h-4 w-4" />
                Live Stores
              </button>
              <button
                type="button"
                onClick={() => setSource("upload")}
                className={`flex flex-col items-center gap-1.5 rounded-xl border p-3 text-xs font-semibold transition-all ${
                  source === "upload"
                    ? "border-emerald-500 bg-emerald-50/70 text-emerald-800"
                    : "border-slate-200 bg-white text-slate-600 hover:bg-slate-50"
                }`}
              >
                <Upload className="h-4 w-4" />
                Upload CSV/JSON
              </button>
              <button
                type="button"
                onClick={() => setSource("sample")}
                className={`flex flex-col items-center gap-1.5 rounded-xl border p-3 text-xs font-semibold transition-all ${
                  source === "sample"
                    ? "border-emerald-500 bg-emerald-50/70 text-emerald-800"
                    : "border-slate-200 bg-white text-slate-600 hover:bg-slate-50"
                }`}
              >
                <Database className="h-4 w-4" />
                Sample Data
              </button>
            </div>
          </div>

          {source === "upload" && (
            <div>
              <label className="mb-1.5 block text-xs font-semibold text-slate-700">
                Select Play Store / App Store Exports (.csv or .json)
              </label>
              <input
                type="file"
                multiple
                accept=".csv,.json"
                onChange={(e) => setFiles(e.target.files)}
                className="w-full rounded-xl border border-dashed border-slate-300 bg-slate-50 p-3 text-xs text-slate-600 file:mr-3 file:rounded-lg file:border-0 file:bg-slate-900 file:px-3 file:py-1.5 file:text-xs file:font-semibold file:text-white"
              />
            </div>
          )}

          <div>
            <div className="mb-1.5 flex items-center justify-between">
              <label className="text-xs font-semibold text-slate-700">
                Rolling Analysis Window
              </label>
              <span className="rounded-md bg-slate-100 px-2 py-0.5 text-xs font-bold text-slate-800">
                {windowWeeks} Weeks
              </span>
            </div>
            <input
              type="range"
              min={8}
              max={12}
              value={windowWeeks}
              onChange={(e) => setWindowWeeks(Number(e.target.value))}
              className="w-full accent-emerald-600"
            />
            <div className="mt-1 flex justify-between text-[11px] text-slate-400">
              <span>8 weeks</span>
              <span>10 weeks</span>
              <span>12 weeks</span>
            </div>
          </div>

          <label className="flex cursor-pointer items-start gap-3 rounded-xl border border-slate-200 bg-slate-50/70 p-3.5">
            <input
              type="checkbox"
              checked={deliver}
              onChange={(e) => setDeliver(e.target.checked)}
              className="mt-0.5 h-4 w-4 rounded accent-emerald-600"
            />
            <div>
              <div className="text-xs font-semibold text-slate-900">
                Publish immediately to Google Docs &amp; Gmail Draft
              </div>
              <div className="text-[11px] text-slate-500">
                Leave unchecked to preview and audit the pulse first (recommended)
              </div>
            </div>
          </label>

          {job && (
            <div className="flex items-center gap-2.5 rounded-xl border border-emerald-200 bg-emerald-50 p-3 text-xs font-medium text-emerald-800">
              {job.status === "completed" ? (
                <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-600" />
              ) : (
                <Loader2 className="h-4 w-4 shrink-0 animate-spin text-emerald-600" />
              )}
              <span>{STAGE_LABELS[job.stage] || job.stage}</span>
            </div>
          )}

          {error && (
            <div className="rounded-xl border border-rose-200 bg-rose-50 p-3 text-xs font-medium text-rose-700">
              {error}
            </div>
          )}

          <div className="flex items-center justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={onClose}
              disabled={submitting}
              className="rounded-xl border border-slate-200 px-4 py-2 text-xs font-semibold text-slate-600 hover:bg-slate-50 disabled:opacity-40"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={submitting}
              className="inline-flex items-center gap-2 rounded-xl bg-[#00B386] px-5 py-2 text-xs font-semibold text-white shadow-sm hover:bg-[#00916D] disabled:opacity-50"
            >
              {submitting && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
              {submitting
                ? "Running Pipeline…"
                : deliver
                  ? "Generate & Publish"
                  : "Generate Preview"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
