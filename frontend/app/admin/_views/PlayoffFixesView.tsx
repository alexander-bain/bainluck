"use client";

import { useMemo, useState } from "react";
import useSWR, { useSWRConfig } from "swr";

import { useAdminAuth } from "@/components/admin/AdminAuthProvider";
import NeedsAdminSecret from "@/components/admin/NeedsAdminSecret";
import { adminFetchJSON } from "@/lib/adminFetch";
import { adminErrorSummary } from "@/lib/adminHealthStatus";
import { destructiveRequest } from "@/lib/destructiveToken";

import { fetchEvalDecisions, saveEvalDecision, type EvalDecision } from "./evalDecisions";
import {
  matchCandidates,
  seasonLabelFromName,
  type GridData,
  type MatchCandidate,
} from "./playoffMatches";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

const LEAGUES = [
  { slug: "nba", label: "NBA" },
  { slug: "nhl", label: "NHL" },
  { slug: "mlb", label: "MLB" },
  { slug: "golf", label: "Golf" },
];

/** A gap this wide usually means two different things were joined. */
const NOTABLE_GAP = 0.15;
const BIG_GAP = 0.3;

const CARD = "rounded-xl border border-surface-border bg-surface-card";
const percent = (p: number, digits = 0) => `${(p * 100).toFixed(digits)}%`;

interface Override {
  id: number;
  type: string;
  source_name: string;
  decision: string;
  context: { reason?: string } | null;
}

async function fetchGrid(league: string): Promise<GridData> {
  const res = await fetch(`${API_URL}/api/playoffs/${league}`);
  if (!res.ok) throw new Error(`The playoff grid answered ${res.status}.`);
  return res.json();
}

/** e.g. "2m ago", "3h ago", "4d ago" */
function relativeTime(iso: string): string {
  const mins = Math.floor((Date.now() - new Date(iso).getTime()) / 60_000);
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins}m ago`;
  const hours = Math.floor(mins / 60);
  return hours < 24 ? `${hours}h ago` : `${Math.floor(hours / 24)}d ago`;
}

function ageTone(iso: string): string {
  const mins = (Date.now() - new Date(iso).getTime()) / 60_000;
  if (mins < 60) return "text-kit-accent";
  return mins < 24 * 60 ? "text-kit-warn" : "text-accent-danger";
}

function LoadError({ what, error }: { what: string; error: unknown }) {
  return (
    <p role="alert" className="text-sm text-accent-danger">
      {what} could not be loaded. {adminErrorSummary(error)}
    </p>
  );
}

function MatchCard({ match }: { match: MatchCandidate }) {
  const { team, cell, spread, context, columnLabel } = match;
  const seasons = Array.from(new Set(cell.sources.map((s) => seasonLabelFromName(s.market_name))));
  const place = [
    team.position && `Currently ${team.position}`,
    team.total_score != null && `(${team.total_score > 0 ? "+" : ""}${team.total_score})`,
    team.thru && `thru ${team.thru}`,
  ].filter(Boolean);

  return (
    <div className={`${CARD} space-y-4 p-4 md:p-5`}>
      <div className="flex items-start justify-between gap-3">
        <div>
          <h3 className="text-lg font-bold text-text-primary">{team.name}</h3>
          <p className="text-sm text-text-secondary-strong">{columnLabel}</p>
          {place.length > 0 && <p className="text-xs text-text-secondary">{place.join(" ")}</p>}
        </div>
        {spread > NOTABLE_GAP && (
          <span
            className={`shrink-0 rounded-lg px-2.5 py-1 text-xs font-bold ${
              spread > BIG_GAP ? "bg-accent-danger/10 text-accent-danger" : "bg-accent-warning/10 text-kit-warn"
            }`}
          >
            {(spread * 100).toFixed(0)} points apart
          </span>
        )}
      </div>

      <ul className="space-y-2">
        {cell.sources.map((s) => {
          const season = seasonLabelFromName(s.market_name);
          return (
            <li key={s.source} className="rounded-lg bg-surface-elevated px-3 py-2">
              <div className="flex items-center justify-between gap-2">
                <span className="flex items-center gap-2 text-sm font-semibold capitalize text-text-primary">
                  {s.source}
                  <span
                    className={`rounded px-1.5 py-0.5 text-[10px] font-bold normal-case ${
                      season === "current" ? "bg-surface-card text-text-muted" : "bg-accent-warning/10 text-kit-warn"
                    }`}
                  >
                    {season === "current" ? "this season" : season}
                  </span>
                </span>
                <span className="font-mono text-base font-bold text-text-primary">{percent(s.probability, 1)}</span>
              </div>
              {s.market_name && (
                <div className="mt-0.5 flex justify-between gap-2 text-xs text-text-secondary">
                  {s.market_id ? (
                    <a
                      href={`/futures/${s.market_id}`}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="text-kit-accent underline"
                    >
                      {s.market_name}
                    </a>
                  ) : (
                    <span>{s.market_name}</span>
                  )}
                  {s.last_updated && (
                    <span className={`shrink-0 font-semibold ${ageTone(s.last_updated)}`}>
                      {relativeTime(s.last_updated)}
                    </span>
                  )}
                </div>
              )}
              <div className="mt-1.5 h-1 overflow-hidden rounded-full bg-surface-border">
                <div className="h-full bg-accent-futures" style={{ width: percent(Math.min(s.probability, 1)) }} />
              </div>
            </li>
          );
        })}
        <li className="flex justify-between px-3 text-sm font-bold text-kit-accent">
          <span>What readers see</span>
          <span className="font-mono">{percent(cell.merged_probability, 1)}</span>
        </li>
      </ul>

      {spread > NOTABLE_GAP && (
        <dl className="space-y-3 text-xs">
          {Object.keys(context.otherColumns).length > 0 && (
            <div>
              <dt className="font-semibold text-text-primary">{team.name} in the other columns</dt>
              {cell.sources.map((s) => {
                const others = context.otherColumns[s.source];
                if (!others) return null;
                return (
                  <dd key={s.source} className="mt-0.5 text-text-secondary-strong">
                    <span className="font-semibold capitalize">{s.source}:</span>{" "}
                    {others.map((o, i) => (
                      <span key={o.label}>
                        {i > 0 && " · "}
                        {/* The same number under another heading usually means the wrong market was joined. */}
                        <span
                          className={
                            Math.abs(o.probability - s.probability) < 0.02 ? "font-bold text-kit-warn" : undefined
                          }
                        >
                          {o.label} {percent(o.probability, 1)}
                          {Math.abs(o.probability - s.probability) < 0.02 && " (same number)"}
                        </span>
                      </span>
                    ))}
                  </dd>
                );
              })}
            </div>
          )}
          {Object.keys(context.peers).length > 0 && (
            <div>
              <dt className="font-semibold text-text-primary">The leaders in this column</dt>
              {cell.sources.map((s) => {
                const peers = context.peers[s.source];
                if (!peers) return null;
                return (
                  <dd key={s.source} className="mt-0.5 text-text-secondary-strong">
                    <span className="font-semibold capitalize">{s.source}:</span>{" "}
                    {peers.map((p) => `${p.name.split(" ").pop()} ${percent(p.probability)}`).join(" · ")}
                  </dd>
                );
              })}
            </div>
          )}
        </dl>
      )}

      {seasons.length > 1 && spread > NOTABLE_GAP && (
        <p className="rounded-lg bg-accent-warning/10 px-3 py-2 text-xs leading-relaxed text-kit-warn">
          These two are from different seasons ({seasons.map((s) => (s === "current" ? "this season" : s)).join(" and ")}),
          so the gap is not a real disagreement. One source has moved on to next season already (
          <a
            href="https://github.com/alexander-bain/bainluck/issues/1113"
            target="_blank"
            rel="noopener noreferrer"
            className="underline"
          >
            #1113
          </a>
          ). That is not a bad match.
        </p>
      )}
    </div>
  );
}

function SavedFixes({ league, label }: { league: string; label: string }) {
  const { secret, mode } = useAdminAuth();
  const { data, error, isLoading, mutate } = useSWR(["playoff-fixes", league, secret], () =>
    adminFetchJSON<{ overrides?: Override[] }>(`/api/admin/matching-review/${league}`, secret),
  );
  const [notice, setNotice] = useState<string | null>(null);
  const fixes = data?.overrides ?? [];

  const undo = async (fix: Override) => {
    setNotice(null);
    const result = await destructiveRequest(`/api/admin/matching-review/${league}/override/${fix.id}`, secret, {
      method: "DELETE",
    });
    if (result.ok) void mutate();
    else setNotice(result.message);
  };

  return (
    <section className="space-y-3">
      <h2 className="text-lg font-bold text-text-primary">
        Saved for {label}
        {data && <span className="ml-2 text-sm font-medium text-text-muted">{fixes.length}</span>}
      </h2>
      {isLoading && <p className="text-sm text-text-muted">Loading…</p>}
      {error && !data && <LoadError what="The saved fixes" error={error} />}
      {data && fixes.length === 0 && <p className="text-sm text-text-secondary">Nothing saved for {label} yet.</p>}
      {fixes.length > 0 && <NeedsAdminSecret action="Undoing one" />}
      {notice && (
        <p role="status" className="text-sm text-text-secondary-strong">
          {notice}
        </p>
      )}
      {fixes.length > 0 && (
        <ul className={`${CARD} divide-y divide-surface-border`}>
          {fixes.map((fix) => (
            <li key={fix.id} className="flex items-center justify-between gap-3 px-4 py-2.5">
              <div className="min-w-0">
                <p className="text-sm font-semibold text-text-primary">{fix.source_name}</p>
                <p className="text-xs text-text-secondary">
                  <span className={fix.decision === "approved" ? "text-kit-accent" : "text-kit-warn"}>
                    {fix.decision}
                  </span>
                  {" · "}
                  {fix.type.replace(/_/g, " ")}
                  {fix.context?.reason && ` · ${fix.context.reason}`}
                </p>
              </div>
              <button
                type="button"
                onClick={() => void undo(fix)}
                disabled={mode === "account"}
                className="min-h-[36px] shrink-0 rounded-lg border border-surface-border bg-surface-card px-3 text-xs font-semibold text-text-primary hover:bg-surface-elevated disabled:opacity-40"
              >
                Undo
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

const ANSWER_LABEL: Record<EvalDecision["decision"], string> = {
  correct: "right match",
  wrong: "bad match",
  interesting: "feature",
  skip: "skipped",
  never: "never feature",
};

function exportDecisions(decisions: EvalDecision[]) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(decisions, null, 2)], { type: "application/json" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = `bainluck-eval-${new Date().toISOString().slice(0, 10)}.json`;
  link.click();
  URL.revokeObjectURL(url);
}

function History({ decisions }: { decisions: EvalDecision[] }) {
  const counts = (["correct", "wrong", "interesting", "never", "skip"] as const).map((answer) => ({
    answer,
    count: decisions.filter((d) => d.decision === answer).length,
  }));

  return (
    <section className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-lg font-bold text-text-primary">
          Everything answered so far
          <span className="ml-2 text-sm font-medium text-text-muted">{decisions.length}</span>
        </h2>
        {decisions.length > 0 && (
          <button
            type="button"
            onClick={() => exportDecisions(decisions)}
            className="min-h-[36px] rounded-lg border border-surface-border bg-surface-card px-3 text-xs font-semibold text-text-primary hover:bg-surface-elevated"
          >
            Export all as JSON
          </button>
        )}
      </div>
      {decisions.length === 0 ? (
        <p className="text-sm text-text-secondary">Nothing yet.</p>
      ) : (
        <>
          <p className="text-sm text-text-secondary-strong">
            {counts.map(({ answer, count }) => `${count} ${ANSWER_LABEL[answer]}`).join(" · ")}
          </p>
          <ul className={`${CARD} divide-y divide-surface-border`}>
            {decisions.slice(0, 50).map((d) => (
              <li key={`${d.market_name}-${d.timestamp}`} className="px-4 py-2.5">
                <p className="text-sm text-text-primary">{d.market_name}</p>
                <p className="text-xs text-text-secondary">
                  <span className="font-semibold">{ANSWER_LABEL[d.decision] ?? d.decision}</span>
                  {d.timestamp && ` · ${new Date(d.timestamp).toLocaleDateString("en-US", { timeZone: "America/Los_Angeles" })}`}
                  {d.context && ` · ${d.context}`}
                </p>
              </li>
            ))}
          </ul>
          {decisions.length > 50 && (
            <p className="text-xs text-text-muted">The newest 50 are shown. The export has them all.</p>
          )}
        </>
      )}
    </section>
  );
}

export default function PlayoffFixesView() {
  const { secret } = useAdminAuth();
  const { mutate } = useSWRConfig();
  const [league, setLeague] = useState("nba");
  const [answered, setAnswered] = useState<Record<string, true>>({});
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  const grid = useSWR(["playoff-grid", league], () => fetchGrid(league));
  const saved = useSWR(["eval-decisions", secret], () => fetchEvalDecisions(secret));

  const candidates = useMemo(() => (grid.data ? matchCandidates(league, grid.data) : []), [grid.data, league]);
  const queue = useMemo(() => {
    const done = new Set((saved.data ?? []).map((d) => d.market_name));
    return candidates.filter((c) => !done.has(c.key) && !answered[c.key]);
  }, [candidates, saved.data, answered]);
  const current = queue[0] ?? null;
  const label = LEAGUES.find((l) => l.slug === league)?.label ?? league;

  const answer = async (match: MatchCandidate, decision: "correct" | "wrong" | "skip") => {
    const values = match.cell.sources.map((s) => `${s.source}=${percent(s.probability)}`).join(", ");
    const names = match.cell.sources
      .filter((s) => s.market_name)
      .map((s) => `${s.source}: "${s.market_name}"`)
      .join(" | ");
    setSaving(true);
    setNotice(null);
    try {
      await saveEvalDecision(secret, {
        sourceName: match.key,
        decision,
        category: "grid",
        reason: `${league} grid, ${values}${names ? ` [${names}]` : ""}`,
      });
    } catch (err) {
      setNotice(`Not saved. ${adminErrorSummary(err)}`);
      setSaving(false);
      return;
    }
    if (decision !== "skip") {
      const params = new URLSearchParams({
        override_type: "dismiss",
        source_name: `${match.team.name}:${match.column}`,
        decision: decision === "correct" ? "approved" : "rejected",
        reason:
          decision === "correct"
            ? `Reviewed: merge OK (${values})`
            : `Reviewed: bad match (${values})${names ? ` — ${names}` : ""}`,
      });
      try {
        await adminFetchJSON(`/api/admin/matching-review/${league}/override?${params}`, secret, { method: "POST" });
        void mutate(["playoff-fixes", league, secret]);
      } catch (err) {
        setNotice(`Your answer is saved, but it could not be added to the ${label} list. ${adminErrorSummary(err)}`);
      }
    }
    setAnswered((a) => ({ ...a, [match.key]: true }));
    setSaving(false);
    void saved.mutate();
  };

  return (
    <div className="max-w-2xl space-y-8">
      <section className="space-y-4">
        <div>
          <h2 className="text-lg font-bold text-text-primary">Were these joined correctly?</h2>
          <p className="mt-1 text-sm leading-relaxed text-text-secondary-strong">
            Each playoff number blends several sources. Say whether both are about the same team and the same
            round. Your answer is kept for whoever fixes the matching; it does not change the grid by itself.
          </p>
        </div>

        <div className="flex flex-wrap gap-2">
          {LEAGUES.map((l) => (
            <button
              key={l.slug}
              type="button"
              aria-pressed={league === l.slug}
              onClick={() => {
                setLeague(l.slug);
                setNotice(null);
              }}
              className={`min-h-[40px] rounded-lg border px-4 text-sm font-semibold ${
                league === l.slug
                  ? "border-kit-accent bg-accent-brand/10 text-kit-accent"
                  : "border-surface-border bg-surface-card text-text-secondary-strong hover:bg-surface-elevated"
              }`}
            >
              {l.label}
            </button>
          ))}
        </div>

        {notice && (
          <p role="status" className="rounded-lg border border-surface-border bg-surface-elevated px-3 py-2 text-sm text-text-secondary-strong">
            {notice}
          </p>
        )}

        {grid.error && !grid.data ? (
          <LoadError what={`The ${label} grid`} error={grid.error} />
        ) : saved.error && !saved.data ? (
          <LoadError what="What has already been answered" error={saved.error} />
        ) : !grid.data || !saved.data ? (
          <p className="text-sm text-text-muted">Loading…</p>
        ) : current ? (
          <>
            <p className="text-xs text-text-muted">{queue.length} left to check</p>
            <MatchCard match={current} />
            <div className="flex gap-2 sm:gap-3">
              <button
                type="button"
                onClick={() => void answer(current, "correct")}
                disabled={saving}
                className="min-h-[44px] flex-1 rounded-lg bg-text-primary px-3 text-sm font-semibold text-text-inverse transition-opacity hover:opacity-90 disabled:opacity-50"
              >
                Right match
              </button>
              <button
                type="button"
                onClick={() => void answer(current, "wrong")}
                disabled={saving}
                className="min-h-[44px] flex-1 rounded-lg border border-surface-border bg-surface-card px-3 text-sm font-semibold text-text-primary hover:bg-surface-elevated disabled:opacity-50"
              >
                Bad match
              </button>
              <button
                type="button"
                onClick={() => void answer(current, "skip")}
                disabled={saving}
                className="min-h-[44px] rounded-lg border border-surface-border bg-surface-card px-4 text-sm font-semibold text-text-secondary-strong hover:bg-surface-elevated disabled:opacity-50"
              >
                Skip
              </button>
            </div>
          </>
        ) : (
          <p className={`${CARD} p-6 text-center text-sm text-text-secondary`}>
            {candidates.length > 0
              ? `All ${candidates.length} ${label} matches have an answer.`
              : `No ${label} number blends more than one source right now.`}
          </p>
        )}
      </section>

      <SavedFixes league={league} label={label} />
      {saved.data && <History decisions={saved.data} />}
    </div>
  );
}
