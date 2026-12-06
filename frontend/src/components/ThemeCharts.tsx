"use client";

import React from "react";
import { Star, TrendingUp } from "lucide-react";
import type { ThemeSummary } from "@/lib/types";

const PALETTE = [
  "#00B386", // Emerald (Groww)
  "#3B82F6", // Royal Blue
  "#6366F1", // Indigo
  "#F59E0B", // Amber
  "#64748B", // Slate
];

function ratingTone(avg: number): string {
  if (avg >= 3.8) return "bg-emerald-50 text-emerald-700 border-emerald-200";
  if (avg >= 2.8) return "bg-amber-50 text-amber-700 border-amber-200";
  return "bg-rose-50 text-rose-700 border-rose-200";
}

export function ThemeVolumeChart({
  allThemes,
  topThemeIds,
}: {
  allThemes: ThemeSummary[];
  topThemeIds: Set<string>;
}) {
  const maxCount = Math.max(...allThemes.map((t) => t.review_count), 1);

  return (
    <div className="rounded-2xl border border-[#E5E9F2] bg-white p-6 shadow-[0_1px_3px_rgba(15,23,42,0.04)]">
      <div className="mb-5 flex items-start justify-between gap-4">
        <div>
          <div className="flex items-center gap-2">
            <h2 className="text-base font-semibold text-slate-900">
              Theme Volume &amp; Sentiment Breakdown
            </h2>
            <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2.5 py-0.5 text-xs font-medium text-emerald-700">
              <TrendingUp className="h-3 w-3" />
              Top {Math.min(3, allThemes.length)} Highlighted
            </span>
          </div>
          <p className="mt-1 text-xs text-slate-500">
            Deterministic counts across all clustered themes (capped at 5 themes max)
          </p>
        </div>
      </div>

      <div className="space-y-4">
        {allThemes.map((theme, idx) => {
          const widthPct = Math.max(6, Math.round((theme.review_count / maxCount) * 100));
          const color = PALETTE[idx % PALETTE.length];
          const isTop = topThemeIds.has(theme.theme_id);

          return (
            <div
              key={theme.theme_id}
              className="rounded-xl border border-slate-100 bg-slate-50/60 p-3.5 transition-colors hover:border-slate-200 hover:bg-slate-50"
            >
              <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <span
                    className="h-2.5 w-2.5 shrink-0 rounded-full"
                    style={{ backgroundColor: color }}
                  />
                  <span className="text-sm font-semibold text-slate-900">
                    {theme.label}
                  </span>
                  {isTop && (
                    <span className="rounded-md bg-slate-900 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-white">
                      Top {idx + 1}
                    </span>
                  )}
                </div>

                <div className="flex items-center gap-2">
                  <span className="text-xs font-semibold text-slate-700">
                    {theme.review_count} reviews
                  </span>
                  <span className="rounded-md bg-white px-2 py-0.5 text-xs font-medium text-slate-600 ring-1 ring-slate-200">
                    {theme.share_pct.toFixed(1)}%
                  </span>
                  <span
                    className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-xs font-semibold ${ratingTone(
                      theme.avg_rating,
                    )}`}
                  >
                    <Star className="h-3 w-3 fill-current" />
                    {theme.avg_rating.toFixed(1)}
                  </span>
                </div>
              </div>

              <div className="h-2.5 w-full overflow-hidden rounded-full bg-slate-200/80">
                <div
                  className="h-full rounded-full transition-all duration-500"
                  style={{ width: `${widthPct}%`, backgroundColor: color }}
                />
              </div>

              {theme.summary && (
                <p className="mt-2 text-xs leading-relaxed text-slate-600">
                  {theme.summary}
                </p>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}

export function ThemeShareDonut({
  allThemes,
  totalReviews,
}: {
  allThemes: ThemeSummary[];
  totalReviews: number;
}) {
  const radius = 64;
  const circumference = 2 * Math.PI * radius;
  const totalShare = allThemes.reduce((acc, t) => acc + t.review_count, 0) || 1;

  const segments = allThemes.reduce<
    Array<{ theme: ThemeSummary; color: string; dash: number; offset: number }>
  >((acc, theme, idx) => {
    const prevUsed = acc.reduce((sum, item) => sum + item.dash, 0);
    const dash = (theme.review_count / totalShare) * circumference;
    acc.push({
      theme,
      color: PALETTE[idx % PALETTE.length],
      dash,
      offset: -prevUsed,
    });
    return acc;
  }, []);

  return (
    <div className="flex h-full flex-col justify-between rounded-2xl border border-[#E5E9F2] bg-white p-6 shadow-[0_1px_3px_rgba(15,23,42,0.04)]">
      <div>
        <h2 className="text-base font-semibold text-slate-900">
          Cluster Distribution
        </h2>
        <p className="mt-1 text-xs text-slate-500">
          Share of feedback across {allThemes.length} mutually exclusive themes
        </p>
      </div>

      <div className="my-6 flex items-center justify-center">
        <div className="relative flex h-44 w-44 items-center justify-center">
          <svg
            viewBox="0 0 160 160"
            className="h-full w-full -rotate-90"
            aria-label="Theme share donut chart"
          >
            <circle
              cx="80"
              cy="80"
              r={radius}
              fill="transparent"
              stroke="#F1F5F9"
              strokeWidth="22"
            />
            {segments.map((seg) => (
              <circle
                key={seg.theme.theme_id}
                cx="80"
                cy="80"
                r={radius}
                fill="transparent"
                stroke={seg.color}
                strokeWidth="22"
                strokeDasharray={`${seg.dash} ${circumference}`}
                strokeDashoffset={seg.offset}
                strokeLinecap="butt"
              />
            ))}
          </svg>
          <div className="absolute inset-0 flex flex-col items-center justify-center text-center">
            <span className="text-2xl font-bold tracking-tight text-slate-900">
              {totalReviews}
            </span>
            <span className="text-[11px] font-medium uppercase tracking-wider text-slate-400">
              Reviews
            </span>
          </div>
        </div>
      </div>

      <div className="space-y-2 border-t border-slate-100 pt-4">
        {segments.map((seg) => (
          <div
            key={seg.theme.theme_id}
            className="flex items-center justify-between text-xs"
          >
            <div className="flex min-w-0 items-center gap-2 pr-2">
              <span
                className="h-2.5 w-2.5 shrink-0 rounded-sm"
                style={{ backgroundColor: seg.color }}
              />
              <span className="truncate font-medium text-slate-700">
                {seg.theme.label}
              </span>
            </div>
            <span className="shrink-0 font-semibold text-slate-900">
              {seg.theme.share_pct.toFixed(0)}%
            </span>
          </div>
        ))}
      </div>
    </div>
  );
}
