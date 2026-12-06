"use client";

import React from "react";
import {
  CheckCircle2,
  Compass,
  Headphones,
  MessageSquareQuote,
  Rocket,
  Star,
} from "lucide-react";
import type { ActionIdea, AudienceType, QuoteCandidate, ThemeSummary } from "@/lib/types";

const AUDIENCE_STYLE: Record<
  AudienceType,
  { badge: string; icon: React.ReactNode; border: string }
> = {
  "Product/Growth": {
    badge: "bg-emerald-50 text-emerald-700 border-emerald-200",
    border: "border-l-emerald-500",
    icon: <Rocket className="h-3.5 w-3.5" />,
  },
  Support: {
    badge: "bg-sky-50 text-sky-700 border-sky-200",
    border: "border-l-sky-500",
    icon: <Headphones className="h-3.5 w-3.5" />,
  },
  Leadership: {
    badge: "bg-indigo-50 text-indigo-700 border-indigo-200",
    border: "border-l-indigo-500",
    icon: <Compass className="h-3.5 w-3.5" />,
  },
};

export function VoicesAndActions({
  quotes,
  actions,
  themes,
}: {
  quotes: QuoteCandidate[];
  actions: ActionIdea[];
  themes: ThemeSummary[];
}) {
  const themeLabelMap = new Map(themes.map((t) => [t.theme_id, t.label]));

  return (
    <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
      {/* Verbatim User Voices */}
      <div className="rounded-2xl border border-[#E5E9F2] bg-white p-6 shadow-[0_1px_3px_rgba(15,23,42,0.04)]">
        <div className="mb-4 flex items-center justify-between">
          <div>
            <h2 className="flex items-center gap-2 text-base font-semibold text-slate-900">
              <MessageSquareQuote className="h-4 w-4 text-emerald-600" />
              Real User Voices
            </h2>
            <p className="mt-0.5 text-xs text-slate-500">
              3 exact verbatim snippets verified word-for-word against scrubbed inputs
            </p>
          </div>
          <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2.5 py-1 text-[11px] font-semibold text-emerald-700">
            <CheckCircle2 className="h-3.5 w-3.5" />
            3/3 Verbatim
          </span>
        </div>

        <div className="space-y-3">
          {quotes.map((quote) => (
            <div
              key={quote.review_id}
              className="rounded-xl border border-slate-100 bg-slate-50/70 p-4"
            >
              <p className="text-sm leading-relaxed text-slate-800">
                &ldquo;{quote.verbatim_text}&rdquo;
              </p>
              <div className="mt-3 flex flex-wrap items-center justify-between gap-2 text-xs">
                <div className="flex items-center gap-2">
                  <span className="rounded-md bg-white px-2 py-0.5 font-medium text-slate-700 ring-1 ring-slate-200">
                    {quote.store === "play_store" ? "Play Store" : "App Store"}
                  </span>
                  <span className="inline-flex items-center gap-1 rounded-md bg-amber-50 px-2 py-0.5 font-semibold text-amber-700 ring-1 ring-amber-200">
                    <Star className="h-3 w-3 fill-current" />
                    {quote.rating}★
                  </span>
                </div>
                <span className="font-mono-code text-[11px] text-slate-400">
                  id:{quote.review_id.slice(0, 8)}
                </span>
              </div>
            </div>
          ))}
        </div>
      </div>

      {/* Stakeholder Next Actions */}
      <div className="rounded-2xl border border-[#E5E9F2] bg-white p-6 shadow-[0_1px_3px_rgba(15,23,42,0.04)]">
        <div className="mb-4 flex items-center justify-between">
          <div>
            <h2 className="text-base font-semibold text-slate-900">
              Recommended Next Actions
            </h2>
            <p className="mt-0.5 text-xs text-slate-500">
              Concrete next steps grounded in top user themes
            </p>
          </div>
          <span className="rounded-full bg-slate-100 px-2.5 py-1 text-[11px] font-semibold text-slate-700">
            {actions.length} Actions
          </span>
        </div>

        <div className="space-y-3">
          {actions.map((action, idx) => {
            const style = AUDIENCE_STYLE[action.audience];
            const themeName = themeLabelMap.get(action.theme_id) || action.theme_id;

            return (
              <div
                key={`${action.theme_id}-${idx}`}
                className={`rounded-xl border border-slate-100 border-l-4 ${style.border} bg-slate-50/70 p-4`}
              >
                <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                  <span
                    className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-semibold ${style.badge}`}
                  >
                    {style.icon}
                    {action.audience}
                  </span>
                  <span className="rounded-md bg-white px-2 py-0.5 text-[11px] font-medium text-slate-500 ring-1 ring-slate-200">
                    {themeName}
                  </span>
                </div>
                <p className="text-sm leading-relaxed text-slate-800">
                  {action.action}
                </p>
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}
