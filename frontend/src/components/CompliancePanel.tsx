"use client";

import React, { useState } from "react";
import {
  Check,
  CheckCircle2,
  Copy,
  ExternalLink,
  FileText,
  Mail,
  ShieldCheck,
  XCircle,
} from "lucide-react";
import type { RunDetailResponse } from "@/lib/types";

type TabId = "doc" | "note" | "audit";

export function CompliancePanel({ run }: { run: RunDetailResponse }) {
  const [tab, setTab] = useState<TabId>("doc");
  const [copied, setCopied] = useState(false);

  const handleCopy = async () => {
    const text = tab === "doc" ? run.doc_preview : run.pulse.rendered_note;
    await navigator.clipboard.writeText(text);
    setCopied(true);
    setTimeout(() => setCopied(false), 1800);
  };

  const passedCount = run.audit.checks.filter((c) => c.passed).length;

  return (
    <div className="rounded-2xl border border-[#E5E9F2] bg-white p-6 shadow-[0_1px_3px_rgba(15,23,42,0.04)]">
      <div className="mb-5 flex flex-wrap items-center justify-between gap-4 border-b border-slate-100 pb-4">
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => setTab("doc")}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-2 text-xs font-semibold transition-colors ${
              tab === "doc"
                ? "bg-slate-900 text-white"
                : "bg-slate-100 text-slate-600 hover:bg-slate-200/70"
            }`}
          >
            <FileText className="h-3.5 w-3.5" />
            Google Doc Preview
          </button>
          <button
            type="button"
            onClick={() => setTab("note")}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-2 text-xs font-semibold transition-colors ${
              tab === "note"
                ? "bg-slate-900 text-white"
                : "bg-slate-100 text-slate-600 hover:bg-slate-200/70"
            }`}
          >
            Weekly Pulse ({run.pulse.word_count}/250w)
          </button>
          <button
            type="button"
            onClick={() => setTab("audit")}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-2 text-xs font-semibold transition-colors ${
              tab === "audit"
                ? "bg-slate-900 text-white"
                : "bg-slate-100 text-slate-600 hover:bg-slate-200/70"
            }`}
          >
            <ShieldCheck className="h-3.5 w-3.5" />
            Compliance Audit ({passedCount}/{run.audit.checks.length})
          </button>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {run.receipt?.doc_url && (
            <a
              href={run.receipt.doc_url}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1.5 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-1.5 text-xs font-semibold text-emerald-700 hover:bg-emerald-100"
            >
              Open Google Doc
              <ExternalLink className="h-3.5 w-3.5" />
            </a>
          )}
          {run.receipt?.gmail_draft_id && (
            <span className="inline-flex items-center gap-1.5 rounded-lg border border-sky-200 bg-sky-50 px-3 py-1.5 text-xs font-semibold text-sky-700">
              <Mail className="h-3.5 w-3.5" />
              Draft Saved ({run.receipt.gmail_draft_id.slice(0, 12)}…)
            </span>
          )}
          {tab !== "audit" && (
            <button
              type="button"
              onClick={handleCopy}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
            >
              {copied ? (
                <>
                  <Check className="h-3.5 w-3.5 text-emerald-600" />
                  Copied
                </>
              ) : (
                <>
                  <Copy className="h-3.5 w-3.5" />
                  Copy
                </>
              )}
            </button>
          )}
        </div>
      </div>

      {tab === "doc" && (
        <pre className="font-mono-code overflow-x-auto rounded-xl border border-slate-200 bg-slate-50 p-5 text-xs leading-relaxed text-slate-800">
          {run.doc_preview}
        </pre>
      )}

      {tab === "note" && (
        <pre className="overflow-x-auto whitespace-pre-wrap rounded-xl border border-slate-200 bg-slate-50 p-5 text-sm leading-relaxed text-slate-800">
          {run.pulse.rendered_note}
        </pre>
      )}

      {tab === "audit" && (
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead>
              <tr className="border-b border-slate-200 text-slate-500">
                <th className="py-2.5 pr-4 font-semibold">Gate</th>
                <th className="py-2.5 pr-4 font-semibold">Requirement</th>
                <th className="py-2.5 pr-4 font-semibold">Result</th>
                <th className="py-2.5 font-semibold">Evidence</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {run.audit.checks.map((check) => (
                <tr key={check.gate_id} className="hover:bg-slate-50/70">
                  <td className="font-mono-code py-3 pr-4 font-semibold text-slate-700">
                    {check.gate_id}
                  </td>
                  <td className="py-3 pr-4 font-medium text-slate-900">
                    {check.description}
                  </td>
                  <td className="py-3 pr-4">
                    {check.passed ? (
                      <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2.5 py-0.5 font-semibold text-emerald-700">
                        <CheckCircle2 className="h-3.5 w-3.5" />
                        Passed
                      </span>
                    ) : (
                      <span className="inline-flex items-center gap-1 rounded-full bg-rose-50 px-2.5 py-0.5 font-semibold text-rose-700">
                        <XCircle className="h-3.5 w-3.5" />
                        Failed
                      </span>
                    )}
                  </td>
                  <td className="py-3 text-slate-600">{check.detail}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
