"use client";

import { useState } from "react";
import { FailedReadNotice } from "@/components/FailedReadNotice";
import { formatProbability, type EventNuggetsResponse } from "@/lib/api";
import { renderedPercent } from "@/lib/renderedPercent";
import {
  formatNuggetMovement,
  visibleEverythingMapEntries,
} from "@/lib/event/ownerNuggetsSwitch";
import type {
  GameNuggetItem,
  KindCountEntry,
  NuggetSubject,
} from "@/lib/ranking/gameNuggetsSession";

interface GameNuggetsStrip13511Props {
  data?: EventNuggetsResponse;
  isLoading?: boolean;
  error?: unknown;
  onRetry?: () => void;
  onOpenSection: (targetSection: string) => void;
  fullListsOpen: boolean;
  onToggleFullLists: () => void;
}

function clampPercent(value: number | null | undefined): number {
  if (typeof value !== "number" || !Number.isFinite(value)) return 0;
  return Math.max(0, Math.min(100, Math.round(value)));
}

function NuggetSubjectArt({
  subject,
  size = "sm",
}: {
  subject?: NuggetSubject | null;
  size?: "sm" | "md";
}) {
  const [broken, setBroken] = useState(false);
  const url = subject?.image_url?.trim();
  if (!url || broken) return null;

  const isHeadshot = subject?.image_kind === "headshot";
  const boxSize = size === "md" ? "w-10 h-10" : "w-7 h-7";
  return (
    <span
      className={`shrink-0 ${boxSize} rounded-full border border-surface-border bg-surface-elevated overflow-hidden flex items-center justify-center`}
    >
      <img
        src={url}
        alt={subject?.name || ""}
        onError={() => setBroken(true)}
        className={
          isHeadshot
            ? "w-full h-full object-cover object-top"
            : "w-5/6 h-5/6 object-contain"
        }
      />
    </span>
  );
}

function MovementBadge({ nugget }: { nugget: GameNuggetItem }) {
  const movement = formatNuggetMovement(nugget);
  if (!movement) return null;
  const positive = (nugget.change_points ?? 0) > 0;
  return (
    <span
      className={`text-[11px] font-semibold tabular-nums ${
        positive ? "text-kit-accent" : "text-accent-danger"
      }`}
    >
      {movement}
    </span>
  );
}

function NuggetCardHeader({ nugget }: { nugget: GameNuggetItem }) {
  return (
    <div className="flex items-center justify-between gap-2 mb-1.5">
      <span className="text-[11px] font-semibold uppercase tracking-wide text-text-secondary">
        {nugget.kind_label}
      </span>
      <MovementBadge nugget={nugget} />
    </div>
  );
}

function NuggetClaimRow({
  nugget,
  probText,
}: {
  nugget: GameNuggetItem;
  probText: string;
}) {
  return (
    <div className="flex items-start justify-between gap-3">
      <div className="flex items-center gap-2.5 min-w-0">
        <NuggetSubjectArt subject={nugget.subject} />
        <p className="text-[13px] font-semibold leading-snug text-text-primary">
          {nugget.claim}
        </p>
      </div>
      <span className="shrink-0 text-base font-extrabold tabular-nums text-text-primary">
        {probText}
      </span>
    </div>
  );
}

function DuelBarBody({
  nugget,
  probText,
}: {
  nugget: GameNuggetItem;
  probText: string;
}) {
  const headlineMatch = probText.match(/^(\d+)%$/);
  const yesPct = headlineMatch
    ? clampPercent(Number(headlineMatch[1]))
    : clampPercent(renderedPercent(nugget.probability));
  const yesText =
    headlineMatch && nugget.probability >= 0.005 && nugget.probability <= 0.995
      ? probText
      : formatProbability(nugget.probability, { open: true });
  const oppositeProb = Math.max(0, 1 - nugget.probability);
  const oppositeText =
    headlineMatch && oppositeProb >= 0.005 && oppositeProb <= 0.995
      ? formatProbability(oppositeProb, {
          rendered: Math.max(0, 100 - yesPct),
          open: true,
        })
      : formatProbability(oppositeProb, { open: true });
  return (
    <>
      <NuggetCardHeader nugget={nugget} />
      <NuggetClaimRow nugget={nugget} probText={probText} />
      <div className="mt-2.5">
        <div className="h-2 rounded-full bg-kit-track overflow-hidden flex">
          <div
            className="h-full bg-kit-accent transition-all"
            style={{ width: `${yesPct}%` }}
          />
        </div>
        <div className="mt-1 flex items-center justify-between text-[11px] tabular-nums text-text-secondary">
          <span>Yes {yesText}</span>
          <span>No {oppositeText}</span>
        </div>
      </div>
    </>
  );
}

function PregameVsNowBody({
  nugget,
  probText,
}: {
  nugget: GameNuggetItem;
  probText: string;
}) {
  const nowPct = clampPercent(nugget.percent);
  const hasPregame =
    typeof nugget.pregame_percent === "number" &&
    Number.isFinite(nugget.pregame_percent);
  const prePct = hasPregame ? clampPercent(nugget.pregame_percent) : null;
  const up = (nugget.change_points ?? 0) >= 0;

  return (
    <>
      <NuggetCardHeader nugget={nugget} />
      <NuggetClaimRow nugget={nugget} probText={probText} />
      <div className="mt-2.5 space-y-1.5">
        {prePct !== null && (
          <div className="flex items-center gap-2 text-[11px]">
            <span className="w-14 shrink-0 text-text-secondary">Pregame</span>
            <div className="flex-1 h-1.5 rounded-full bg-kit-track overflow-hidden">
              <div
                className="h-full rounded-full bg-text-muted/50"
                style={{ width: `${prePct}%` }}
              />
            </div>
            <span className="w-9 text-right tabular-nums font-medium text-text-secondary">
              {prePct}%
            </span>
          </div>
        )}
        <div className="flex items-center gap-2 text-[11px]">
          <span className="w-14 shrink-0 font-medium text-text-primary">Now</span>
          <div className="flex-1 h-2 rounded-full bg-kit-track overflow-hidden">
            <div
              className={`h-full rounded-full ${
                up ? "bg-kit-accent" : "bg-accent-danger"
              }`}
              style={{ width: `${nowPct}%` }}
            />
          </div>
          <span className="w-9 text-right tabular-nums font-semibold text-text-primary">
            {probText}
          </span>
        </div>
      </div>
    </>
  );
}

function LadderBody({
  nugget,
  probText,
}: {
  nugget: GameNuggetItem;
  probText: string;
}) {
  const pct = clampPercent(nugget.percent);
  return (
    <>
      <NuggetCardHeader nugget={nugget} />
      <NuggetClaimRow nugget={nugget} probText={probText} />
      <div className="mt-2.5">
        <div className="relative h-2.5 rounded-full bg-kit-track">
          <div
            className="h-full rounded-full bg-text-primary/80"
            style={{ width: `${pct}%` }}
          />
          {[25, 50, 75].map((mark) => (
            <span
              key={mark}
              className="absolute top-0 bottom-0 w-px bg-surface-card/80"
              style={{ left: `${mark}%` }}
            />
          ))}
          <span
            className="absolute top-1/2 -translate-y-1/2 -translate-x-1/2 w-3 h-3 rounded-full bg-kit-accent border-2 border-surface-card"
            style={{ left: `${pct}%` }}
          />
        </div>
        <div className="mt-1 flex items-center justify-between text-[11px] font-medium tabular-nums text-text-secondary">
          <span>0%</span>
          <span>50%</span>
          <span>100%</span>
        </div>
      </div>
    </>
  );
}

function HistoryLineBody({
  nugget,
  probText,
}: {
  nugget: GameNuggetItem;
  probText: string;
}) {
  const isSteady =
    typeof nugget.change_points !== "number" ||
    !Number.isFinite(nugget.change_points) ||
    Math.round(nugget.change_points) === 0;
  const steadyCaption =
    nugget.change_since === "pregame" ? "Steady since pregame" : "Steady in 24h";

  return (
    <>
      <NuggetCardHeader nugget={nugget} />
      <NuggetClaimRow nugget={nugget} probText={probText} />
      {isSteady && (
        <p className="mt-1.5 text-[11px] font-medium text-text-secondary">
          {steadyCaption}
        </p>
      )}
    </>
  );
}

function FacesRowBody({
  nugget,
  probText,
}: {
  nugget: GameNuggetItem;
  probText: string;
}) {
  const pct = clampPercent(nugget.percent);
  const subjectName = nugget.subject?.name?.trim() || "";
  const showSubject =
    Boolean(subjectName) &&
    !nugget.claim.toLowerCase().startsWith(subjectName.toLowerCase());

  return (
    <>
      <NuggetCardHeader nugget={nugget} />
      <div className="flex items-center gap-3">
        <NuggetSubjectArt subject={nugget.subject} size="md" />
        <div className="min-w-0 flex-1">
          {showSubject && (
            <div className="text-xs font-semibold text-text-secondary truncate">
              {subjectName}
            </div>
          )}
          <p className="text-[13px] font-semibold leading-snug text-text-primary">
            {nugget.claim}
          </p>
        </div>
        <span className="shrink-0 text-lg font-extrabold tabular-nums text-text-primary">
          {probText}
        </span>
      </div>
      <div className="mt-2 h-1.5 rounded-full bg-kit-track overflow-hidden">
        <div
          className="h-full rounded-full bg-kit-accent"
          style={{ width: `${pct}%` }}
        />
      </div>
    </>
  );
}

function NuggetCard({ nugget }: { nugget: GameNuggetItem }) {
  const probText = formatProbability(nugget.probability, { open: true });
  const renderedForm =
    nugget.form === "pregame_vs_now" ||
    nugget.form === "ladder" ||
    nugget.form === "history_line" ||
    nugget.form === "faces_row"
      ? nugget.form
      : "duel_bar";

  return (
    <article
      data-nugget-form={renderedForm}
      data-nugget-kind={nugget.kind}
      className="rounded-xl border border-surface-border bg-surface-card p-3.5 shadow-card"
    >
      {renderedForm === "pregame_vs_now" ? (
        <PregameVsNowBody nugget={nugget} probText={probText} />
      ) : renderedForm === "ladder" ? (
        <LadderBody nugget={nugget} probText={probText} />
      ) : renderedForm === "history_line" ? (
        <HistoryLineBody nugget={nugget} probText={probText} />
      ) : renderedForm === "faces_row" ? (
        <FacesRowBody nugget={nugget} probText={probText} />
      ) : (
        <DuelBarBody nugget={nugget} probText={probText} />
      )}
    </article>
  );
}

function EverythingMap({
  entries,
  onOpenSection,
  fullListsOpen,
  onToggleFullLists,
  canToggleLists,
}: {
  entries: KindCountEntry[];
  onOpenSection: (targetSection: string) => void;
  fullListsOpen: boolean;
  onToggleFullLists: () => void;
  canToggleLists: boolean;
}) {
  const visible = visibleEverythingMapEntries(entries);
  if (visible.length === 0) return null;

  return (
    <div
      data-testid="everything-on-this-game-map"
      className="rounded-xl border border-surface-border bg-surface-card p-3.5 shadow-card"
    >
      <h3 className="text-xs font-semibold uppercase tracking-wide text-text-secondary mb-2.5">
        Everything on this game
      </h3>
      <div className="grid grid-cols-2 gap-2">
        {visible.map((entry) => (
          <button
            key={entry.kind}
            type="button"
            data-nugget-map-kind={entry.kind}
            onClick={() => onOpenSection(entry.target_section)}
            className="flex items-center justify-between gap-2 rounded-lg border border-surface-border bg-surface-elevated px-3 py-2 text-left hover:border-text-muted transition-colors"
          >
            <span className="text-xs font-medium text-text-primary truncate">
              {entry.label}
            </span>
            <span className="shrink-0 flex items-center gap-1 text-xs font-semibold tabular-nums text-text-secondary">
              {entry.count}
              <span aria-hidden="true">→</span>
            </span>
          </button>
        ))}
      </div>
      {canToggleLists && (
        <div className="mt-2.5 pt-2.5 border-t border-surface-border flex justify-end">
          <button
            type="button"
            data-testid="nuggets-toggle-full-lists"
            onClick={onToggleFullLists}
            className="text-xs font-medium text-text-secondary hover:text-text-primary transition-colors"
          >
            {fullListsOpen ? "Hide full lists" : "Open all existing lists"}
          </button>
        </div>
      )}
    </div>
  );
}

export default function GameNuggetsStrip13511({
  data,
  isLoading = false,
  error = null,
  onRetry,
  onOpenSection,
  fullListsOpen,
  onToggleFullLists,
}: GameNuggetsStrip13511Props) {
  const nuggets = (data?.nuggets ?? []).slice(0, 8);
  const mapEntries = data?.everything_map ?? [];

  return (
    <section
      data-testid="game-nuggets-strip-13511"
      className="space-y-2.5 min-w-0"
      aria-label="Key numbers"
    >
      <div className="flex items-baseline justify-between gap-2 px-0.5">
        <h2 className="text-sm font-bold text-text-primary">Key numbers</h2>
        {nuggets.length > 0 && (
          <span className="text-xs text-text-secondary tabular-nums">
            {nuggets.length === 1
              ? "1 highlight"
              : `${nuggets.length} highlights`}
          </span>
        )}
      </div>

      {isLoading && !data && (
        <div
          data-testid="game-nuggets-loading"
          className="space-y-2.5 animate-pulse"
        >
          {[0, 1, 2].map((i) => (
            <div
              key={i}
              className="h-24 rounded-xl border border-surface-border bg-surface-card"
            />
          ))}
        </div>
      )}

      {!isLoading && Boolean(error) && nuggets.length === 0 && (
        <div data-testid="game-nuggets-error">
          <FailedReadNotice
            compact
            message="Highlights could not be loaded right now."
            onRetry={onRetry}
          />
        </div>
      )}

      {!isLoading && !error && nuggets.length === 0 && (
        <div
          data-testid="game-nuggets-empty"
          role="status"
          className="rounded-xl border border-surface-border bg-surface-card p-4 text-xs text-text-secondary"
        >
          No ranked highlights ready for this game yet.
        </div>
      )}

      {nuggets.length > 0 && (
        <div className="grid grid-cols-1 gap-2.5">
          {nuggets.map((nugget) => (
            <NuggetCard key={nugget.id} nugget={nugget} />
          ))}
        </div>
      )}

      <EverythingMap
        entries={mapEntries}
        onOpenSection={onOpenSection}
        fullListsOpen={fullListsOpen}
        onToggleFullLists={onToggleFullLists}
        canToggleLists={nuggets.length > 0}
      />
    </section>
  );
}
