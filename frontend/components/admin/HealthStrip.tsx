"use client";

import Link from "next/link";
import useSWR from "swr";

import { useAdminAuth } from "@/components/admin/AdminAuthProvider";
import {
  budgetGlance,
  dailyGameDays,
  siteGlance,
  workersGlance,
  type GameReport,
  type Glance,
  type ReadyReport,
  type Tone,
} from "@/components/admin/atAGlance";
import type { QuotaSection, WorkerSection } from "@/lib/adminDashboardReport";
import { adminFetchJSON } from "@/lib/adminFetch";
import { adminHref, adminSection } from "@/lib/adminSections";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

const DOT: Record<Tone, string> = {
  good: "bg-accent-live",
  warn: "bg-accent-warning",
  bad: "bg-accent-danger",
  wait: "bg-text-muted",
};

/** The dot is colour only, so the same thing is said in words for a screen reader. */
const DOT_WORDS: Record<Tone, string> = { good: "Good", warn: "Needs attention", bad: "Problem", wait: "No verdict yet" };

const TILE = "rounded-xl border border-surface-border bg-surface-card p-4";

function Dot({ tone }: { tone: Tone }) {
  return (
    <>
      <span className={`h-2 w-2 shrink-0 rounded-full ${DOT[tone]}`} aria-hidden="true" />
      <span className="sr-only">{DOT_WORDS[tone]}:</span>
    </>
  );
}

function Tile({ label, glance, wide }: { label: string; glance: Glance; wide?: boolean }) {
  return (
    <div className={`${TILE} ${wide ? "col-span-2 lg:col-span-1" : ""}`}>
      <p className="text-xs font-medium text-text-secondary-strong">{label}</p>
      <p className="mt-1 flex items-center gap-2 text-lg font-bold text-text-primary">
        <Dot tone={glance.tone} />
        {glance.headline}
      </p>
      <p className="mt-1 text-xs leading-relaxed text-text-secondary">{glance.detail}</p>
    </div>
  );
}

const WAITING: Glance = { tone: "wait", headline: "…", detail: "Checking" };

/** The first thing on the Health page: four answers, no charts. */
export default function HealthStrip({
  dashboard,
  dashboardFailed,
}: {
  dashboard: { quota?: QuotaSection; worker?: WorkerSection } | undefined;
  dashboardFailed: boolean;
}) {
  const { secret } = useAdminAuth();
  // Same key and request as the performance card further down, so it is asked once.
  const { data: ready, error: readyError } = useSWR<ReadyReport>(
    "health-ready",
    () => fetch(`${API_URL}/health/ready`).then((r) => r.json()),
    { refreshInterval: 300000 },
  );
  const { data: game, error: gameError } = useSWR<GameReport>(
    ["daily-readiness", secret],
    () => adminFetchJSON<GameReport>("/api/guess/admin/quality?days=2", secret),
    { refreshInterval: 300000 },
  );
  // No dashboard yet is "checking"; a dashboard that failed is "no reading", which the functions say.
  const waiting = !dashboard && !dashboardFailed;

  return (
    <section aria-label="At a glance" className="grid grid-cols-2 gap-3 lg:grid-cols-4">
      <Tile label="Site" glance={siteGlance(ready, Boolean(readyError))} />
      <Link
        href={adminHref(adminSection("content"), "daily-game")}
        className={`${TILE} order-first col-span-2 transition-colors hover:bg-surface-elevated lg:order-none lg:col-span-1`}
      >
        <p className="text-xs font-medium text-text-secondary-strong">Daily game</p>
        {game ? (
          <ul className="mt-1.5 space-y-1.5">
            {dailyGameDays(game, Date.now()).map((day) => (
              <li key={day.label} className="flex items-baseline gap-2 text-sm leading-snug text-text-primary">
                <Dot tone={day.tone} />
                <span>
                  <span className="font-bold">{day.label}.</span> {day.text}
                </span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="mt-1.5 flex items-center gap-2 text-sm text-text-primary">
            <Dot tone="wait" />
            {gameError ? "Could not be checked" : "Checking"}
          </p>
        )}
      </Link>
      <Tile label="Odds budget" glance={waiting ? WAITING : budgetGlance(dashboard?.quota)} />
      <Tile wide label="Workers" glance={waiting ? WAITING : workersGlance(dashboard?.worker)} />
    </section>
  );
}
