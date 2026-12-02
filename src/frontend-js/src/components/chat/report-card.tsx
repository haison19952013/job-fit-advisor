"use client";

import { useEffect, useState } from "react";

import { Markdown } from "@/components/chat/markdown";
import { Pill } from "@/components/ui/pill";
import { type ChatApi, chatApi } from "@/lib/browser";
import type { Tone } from "@/lib/logs";
import type { RankingRow } from "@/lib/schemas";

const BUCKET_TONE: Record<string, Tone> = { strong_fit: "ok", stretch: "warn", poor_fit: "danger" };

const DIMENSIONS = [
  { key: "skills", label: "Skills" },
  { key: "experience", label: "Experience" },
  { key: "education", label: "Education" },
] as const;

const clamp = (value: number) => Math.max(0, Math.min(100, Math.round(value)));

/** One dimension of a score: its name, a bar and the number, or "not asked" when the posting does not ask for it. */
function SubScore({ label, value }: { label: string; value: number | null | undefined }) {
  return (
    <div className="space-y-0.5 text-xs text-muted-foreground">
      <div className="flex justify-between">
        <span>{label}</span>
        <span className="tabular-nums">{value == null ? "not asked" : `${clamp(value)}/100`}</span>
      </div>
      <div className="h-1 overflow-hidden rounded-full bg-muted" aria-hidden="true">
        {value != null && <div className="h-full rounded-full bg-primary/60" style={{ width: `${clamp(value)}%` }} />}
      </div>
    </div>
  );
}

/** The ranking as a card: one row per job with its bucket in words and its overall score as a bar. */
export function RankingCard({ ranking }: { ranking: RankingRow[] }) {
  return (
    <ol aria-label="Ranking" className="space-y-2 rounded-2xl border border-border bg-card p-4 shadow-sm">
      {ranking.map((row, index) => {
        const score = clamp(row.overall);
        const withDimensions = DIMENSIONS.some(({ key }) => key in row);
        return (
          <li key={`${row.job}-${index}`} className="space-y-1">
            <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
              <span className="font-medium break-words">
                {index + 1}. {row.job}
              </span>
              <span className="flex items-center gap-2">
                <Pill tone={BUCKET_TONE[row.bucket] ?? "muted"}>{row.bucket.replaceAll("_", " ")}</Pill>
                <span className="tabular-nums">{score}/100</span>
              </span>
            </div>
            <div className="h-1.5 overflow-hidden rounded-full bg-muted" aria-hidden="true">
              <div className="h-full rounded-full bg-primary" style={{ width: `${score}%` }} />
            </div>
            {withDimensions && (
              <div className="grid grid-cols-1 gap-x-4 gap-y-1 pt-1 sm:grid-cols-3">
                {DIMENSIONS.map(({ key, label }) => (
                  <SubScore key={key} label={label} value={row[key]} />
                ))}
              </div>
            )}
          </li>
        );
      })}
    </ol>
  );
}

type Loaded = { text: string } | { problem: string } | null;

/** The full report, read when the card appears and drawn by the safe renderer. */
export function ReportCard({ reportId, api = chatApi }: { reportId: string; api?: ChatApi }) {
  const [loaded, setLoaded] = useState<Loaded>(null);
  useEffect(() => {
    let current = true;
    api
      .report(reportId)
      .then((text) => current && setLoaded({ text }))
      .catch((error: unknown) =>
        current && setLoaded({ problem: error instanceof Error ? error.message : "The report could not be loaded." }),
      );
    return () => {
      current = false;
    };
  }, [api, reportId]);

  return (
    <details open className="rounded-2xl border border-border bg-card p-4 shadow-sm">
      <summary className="cursor-pointer text-sm font-medium">Full report</summary>
      <div className="mt-2">
        {loaded === null ? (
          <p className="text-sm text-muted-foreground">Loading the report...</p>
        ) : "problem" in loaded ? (
          <p role="alert" className="text-sm text-danger">
            {loaded.problem}
          </p>
        ) : (
          <Markdown>{loaded.text}</Markdown>
        )}
      </div>
    </details>
  );
}
