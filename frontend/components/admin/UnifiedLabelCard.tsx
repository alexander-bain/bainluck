"use client";

import { QuietFillPercentBox } from "@/components/discover/QuietFillPercentBox";
import { formatDeclaredOrInstantDate } from "@/lib/gameTimeLabel";
import { BELOW_ONE_PERCENT } from "@/lib/probabilityDisplay";
import {
  type ClaimTruthCardData,
  type ComparePairCardData,
  type ComparePairSide,
  type KeepFixDropCardData,
  type QuestionKind,
  type ReaderCardLayout,
  type ReaderCardRow,
} from "@/lib/ranking/unifiedLabelSession";

const ISO_CALENDAR_DATE_PATTERN =
  /\b(\d{4}-\d{2}-\d{2})(?:T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2}))?\b/g;

function isValidCalendarDate(ymd: string): boolean {
  const [y, m, d] = ymd.split("-").map(Number);
  const probe = new Date(Date.UTC(y, m - 1, d));
  return (
    probe.getUTCFullYear() === y &&
    probe.getUTCMonth() === m - 1 &&
    probe.getUTCDate() === d
  );
}

/**
 * Call 371 item 7: replace raw wire ISO dates (e.g. `2028-07-26`) in a card's
 * top eyebrow line with the reader-facing format (`Jul 26, 2028`), leaving
 * pre-formatted labels ("2026 Season", "Nov 30, 2026") untouched.
 */
export function formatLabelCardEyebrowDate(raw: string | null | undefined): string {
  const trimmed = raw?.trim() ?? "";
  if (!trimmed) return "";
  return trimmed.replace(ISO_CALENDAR_DATE_PATTERN, (match, ymd: string) => {
    if (!isValidCalendarDate(ymd)) return match;
    const formatted = formatDeclaredOrInstantDate(
      match,
      { month: "short", day: "numeric", year: "numeric" },
      [],
    );
    return formatted || match;
  });
}

interface UnifiedLabelCardProps {
  kind: QuestionKind;
  prompt: string;
  card: ClaimTruthCardData | ComparePairCardData | KeepFixDropCardData;
}

function kindBadgeText(kind: QuestionKind): string {
  switch (kind) {
    case "assigned_card":
      return "Assigned review";
    case "discover_single":
      return "Discover card";
    case "grouping_judge":
      return "Grouping";
    case "compare_pair":
      return "Compare A vs B";
    case "claim_truth":
      return "Claim check";
    case "keep_fix_drop":
    default:
      return "Card check";
  }
}

export default function UnifiedLabelCard({ kind, prompt, card }: UnifiedLabelCardProps) {
  const checkSentence = card.what_to_check[0];

  return (
    <div className="rounded-xl border border-surface-border bg-surface-card p-4 shadow-sm">
      <div className="mb-2 flex items-center gap-2">
        <span className="inline-block rounded-full border border-surface-border bg-surface-elevated px-2.5 py-0.5 text-[11px] font-semibold uppercase tracking-wide text-text-secondary-strong">
          {"layout" in card && card.layout === "fun_pair" ? "Fun pairings" : kindBadgeText(kind)}
        </span>
      </div>
      <h2 className="text-xl font-bold leading-snug text-text-primary">{prompt}</h2>

      {kind === "claim_truth" && <ClaimTruthBody card={card as ClaimTruthCardData} />}
      {kind === "compare_pair" && (
        <ComparePairBody prompt={prompt} card={card as ComparePairCardData} />
      )}
      {(kind === "assigned_card" || kind === "keep_fix_drop" || kind === "discover_single" || kind === "grouping_judge") && (
        <KeepFixDropBody prompt={prompt} card={card as KeepFixDropCardData} />
      )}

      {checkSentence && (
        <p className="mt-3 text-sm leading-relaxed text-text-secondary-strong">
          {checkSentence}
        </p>
      )}
    </div>
  );
}

function ClaimTruthBody({ card }: { card: ClaimTruthCardData }) {
  return (
    <div className="mt-3 space-y-3">
      <div className="rounded-2xl border border-surface-border bg-surface-deep p-3.5 shadow-sm">
        <div className="text-[11px] font-bold uppercase tracking-wider text-accent-brand">
          {[card.category, formatLabelCardEyebrowDate(card.date_line)].filter(Boolean).join(" · ")}
        </div>
        <h2 className="mt-1.5 text-base font-semibold leading-snug text-text-primary">
          {card.title}
        </h2>
        {card.outcomes.length > 0 && (
          <div className="mt-2.5 flex flex-wrap gap-1.5">
            {card.outcomes.map((name) => (
              <span
                key={name}
                className="rounded-md border border-surface-border bg-surface-card px-2 py-0.5 text-xs font-medium text-text-primary"
              >
                {name}
              </span>
            ))}
          </div>
        )}
        {card.rules_note && (
          <p className="mt-2 text-xs leading-relaxed text-text-secondary-strong">
            {card.rules_note}
          </p>
        )}
      </div>

      <div className="rounded-lg border border-accent-brand bg-accent-brand/5 p-3">
        <p className="text-xs font-semibold uppercase tracking-wide text-text-secondary-strong">
          Claim to check
        </p>
        <p className="mt-1 text-sm font-medium leading-relaxed text-text-primary">
          “{card.claim_text}”
        </p>
      </div>
    </div>
  );
}

function isGameCardLabelFace({
  prompt,
  source,
  category,
}: {
  prompt?: string | null;
  source?: string | null;
  category?: string | null;
}): boolean {
  const cleanSource = (source ?? "").trim().toLowerCase();
  if (cleanSource.startsWith("guess")) return true;
  const cleanPrompt = (prompt ?? "").trim().toLowerCase();
  if (cleanPrompt.includes("game card") || cleanPrompt.includes("rodeo card")) return true;
  const cleanCategory = (category ?? "").trim().toLowerCase();
  if (
    cleanCategory === "rodeo" ||
    cleanCategory.startsWith("rodeo ·") ||
    cleanCategory.startsWith("rodeo ")
  ) {
    return true;
  }
  return false;
}

function ComparePairBody({ prompt, card }: { prompt: string; card: ComparePairCardData }) {
  const sides: ComparePairSide[] = [card.card_a, card.card_b];
  if (card.layout === "fun_pair") {
    return (
      <div className="mt-3 space-y-2">
        <p className="text-sm font-semibold text-text-secondary-strong">{card.context_line}</p>
        <div className="grid grid-cols-2 gap-2">
          {sides.map((side) => (
            <div
              key={side.label}
              className="min-w-0 rounded-xl border border-surface-border bg-surface-deep p-3 text-base font-semibold leading-snug text-text-primary [overflow-wrap:anywhere]"
            >
              {side.title}
            </div>
          ))}
        </div>
      </div>
    );
  }
  return (
    <div className="mt-3 space-y-3">
      {sides.map((side) => (
        <div key={side.label} className="space-y-1.5">
          <span className="inline-block rounded-md border border-surface-border bg-surface-elevated px-2 py-0.5 text-xs font-semibold text-text-primary">
            {side.label}
          </span>
          <DiscoverReaderCard
            prompt={prompt}
            source={side.source}
            category={side.category || ""}
            eyebrowDate={side.eyebrow_date || ""}
            title={side.title}
            headline={side.headline}
            cardStyle={side.layout || "rows"}
            rows={side.preview_rows || []}
            footerNote={side.footer_note}
          />
        </div>
      ))}
    </div>
  );
}

function KeepFixDropBody({ prompt, card }: { prompt: string; card: KeepFixDropCardData }) {
  return (
    <div className="mt-3">
      <DiscoverReaderCard
        prompt={prompt}
        source={card.source}
        category={card.category}
        eyebrowDate={card.date_line}
        title={card.title}
        headline={card.headline}
        cardStyle={card.layout || "rows"}
        rows={card.preview_rows || []}
        footerNote={card.footer_note}
      />
    </div>
  );
}

function formatCardPercent(percent: number): string {
  return percent < 1 ? BELOW_ONE_PERCENT : `${percent}%`;
}

function DiscoverReaderCard({
  prompt,
  source,
  category,
  eyebrowDate,
  title,
  headline,
  cardStyle,
  rows,
  footerNote,
}: {
  prompt?: string;
  source?: string;
  category: string;
  eyebrowDate: string;
  title: string;
  headline?: string | null;
  cardStyle: ReaderCardLayout;
  rows: ReaderCardRow[];
  footerNote?: string | null;
}) {
  const eyebrow = [category, formatLabelCardEyebrowDate(eyebrowDate)].filter(Boolean).join(" · ");
  const hasHeadline = Boolean(headline && headline.trim());
  const gameCard = isGameCardLabelFace({ prompt, source, category });
  const primaryLine = gameCard && hasHeadline ? headline! : title;
  const secondaryLine = gameCard ? (hasHeadline ? title : null) : hasHeadline ? headline! : null;
  const firstRow = rows[0];
  const secondRow = rows[1];

  return (
    <div className="rounded-2xl border border-surface-border bg-surface-deep p-3.5 shadow-sm">
      {eyebrow && (
        <div className="text-[11px] font-bold uppercase tracking-wider text-accent-brand">
          {eyebrow}
        </div>
      )}

      <h2 className="mt-1 text-base font-bold leading-snug text-text-primary">
        {primaryLine}
      </h2>
      {secondaryLine && secondaryLine.trim() && (
        <p className="mt-0.5 text-xs leading-snug text-text-secondary-strong">
          {secondaryLine}
        </p>
      )}

      {cardStyle === "binary" && firstRow && (
        <div className="mt-3 space-y-1.5">
          {typeof firstRow.percent === "number" ? (
            <>
              <div className="flex items-center justify-between text-xs font-semibold text-text-primary">
                <span>
                  {firstRow.label} {formatCardPercent(firstRow.percent)}
                </span>
                {secondRow && typeof secondRow.percent === "number" && (
                  <span className="text-text-secondary-strong">
                    {secondRow.label} {formatCardPercent(secondRow.percent)}
                  </span>
                )}
              </div>
              <div className="h-2.5 w-full overflow-hidden rounded-full bg-surface-elevated">
                <div
                  className="h-full rounded-full bg-accent-brand"
                  style={{ width: `${Math.min(100, Math.max(0, firstRow.percent))}%` }}
                />
              </div>
            </>
          ) : (
            <div className="flex items-center gap-2">
              {rows.map((r) => (
                <div
                  key={r.label}
                  className="flex flex-1 items-center justify-between rounded-lg border border-surface-border bg-surface-card px-2.5 py-1.5 text-xs font-semibold text-text-primary"
                >
                  <span>{r.label}</span>
                  <span>{r.display_value ?? ""}</span>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {(cardStyle === "rows" || cardStyle === "bars") && rows.length > 0 && (
        <div className="mt-3 space-y-1.5">
          {rows.map((r) => (
            <div
              key={r.label}
              className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-2 rounded-lg border border-surface-border/70 bg-surface-card px-2.5 py-1.5"
            >
              <span className="text-sm font-medium text-text-primary [overflow-wrap:anywhere]">
                {r.label}
              </span>
              {typeof r.percent === "number" ? (
                <QuietFillPercentBox percent={r.percent} tone="emerald">
                  <span className="text-xs font-semibold tabular-nums text-text-primary">
                    {formatCardPercent(r.percent)}
                  </span>
                </QuietFillPercentBox>
              ) : (
                <span className="inline-flex min-w-[3.5rem] justify-end rounded-md border border-surface-border bg-surface-elevated px-2 py-0.5 text-xs font-semibold tabular-nums text-text-primary">
                  {r.display_value ?? ""}
                </span>
              )}
              {cardStyle === "bars" && typeof r.percent === "number" && (
                <span aria-hidden="true" className="col-span-2 h-1.5 overflow-hidden rounded-full bg-surface-elevated">
                  <span className="block h-full rounded-full bg-accent-brand"
                    style={{ width: `${Math.max(0, Math.min(r.percent, 100))}%` }} />
                </span>
              )}
            </div>
          ))}
        </div>
      )}

      {footerNote && (
        <p className="mt-2 text-xs font-medium text-accent-brand">{footerNote}</p>
      )}
    </div>
  );
}
