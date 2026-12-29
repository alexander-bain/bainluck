"use client";

import { useState } from "react";
import { VerdictCircleMark } from "@/app/guess/CardReveal";
import { QuietFillPercentBox } from "@/components/discover/QuietFillPercentBox";
import { formatDeclaredOrInstantDate } from "@/lib/gameTimeLabel";
import { ABOVE_NINETY_NINE_PERCENT, BELOW_ONE_PERCENT } from "@/lib/probabilityDisplay";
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
  itemKey?: string;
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

function isDiscoverSourceFace(
  kind: QuestionKind,
  card: ClaimTruthCardData | ComparePairCardData | KeepFixDropCardData,
): boolean {
  if (kind !== "keep_fix_drop" && kind !== "assigned_card") return false;
  const src = "source" in card ? (card.source ?? "").trim().toLowerCase() : "";
  return src === "discover";
}

function categoryEmoji(category: string): string {
  const c = category.toLowerCase();
  if (c.includes("nba") || c.includes("basket")) return "🏀";
  if (c.includes("nfl") || c.includes("foot")) return "🏈";
  if (c.includes("mlb") || c.includes("base")) return "⚾";
  if (c.includes("nhl") || c.includes("hock")) return "🏒";
  if (c.includes("golf") || c.includes("masters")) return "⛳";
  if (c.includes("soccer") || c.includes("epl") || c.includes("cup")) return "⚽";
  if (c.includes("mma") || c.includes("ufc") || c.includes("box")) return "🥊";
  if (c.includes("tennis")) return "🎾";
  if (c.includes("politic") || c.includes("elect")) return "🏛️";
  if (c.includes("econ") || c.includes("fed") || c.includes("rate")) return "📈";
  if (c.includes("entertain") || c.includes("oscar") || c.includes("film") || c.includes("tv")) {
    return "🎬";
  }
  if (c.includes("weather") || c.includes("temp")) return "🌤️";
  if (c.includes("tech") || c.includes("ai")) return "⚡";
  if (c.includes("science") || c.includes("space")) return "🔭";
  return "🍀";
}

function categoryTopBorder(category: string): string {
  const c = category.toLowerCase();
  if (c.includes("politic") || c.includes("elect")) return "border-t-accent-futures";
  if (c.includes("entertain") || c.includes("oscar") || c.includes("film") || c.includes("tv")) {
    return "border-t-accent-warning";
  }
  if (c.includes("econ") || c.includes("fed") || c.includes("rate")) return "border-t-accent-brand";
  if (c.includes("weather")) return "border-t-accent-live";
  return "border-t-accent-futures";
}

function formatCardPercent(percent: number): string {
  return percent < 1 ? BELOW_ONE_PERCENT : `${percent}%`;
}

/**
 * How full to draw a row's box, or `null` for a row without a percent.
 *
 * #12288 — a whole 100 is a result. An open market that rounds to it is sent as the
 * words ">99%" instead, and is drawn just short of full.
 */
function rowFill(row: ReaderCardRow): number | null {
  if (typeof row.percent === "number") return row.percent;
  return row.display_value === ABOVE_NINETY_NINE_PERCENT ? 99 : null;
}

function rowText(row: ReaderCardRow): string {
  return typeof row.percent === "number" ? formatCardPercent(row.percent) : row.display_value ?? "";
}

export default function UnifiedLabelCard({
  kind,
  prompt,
  card,
  itemKey,
}: UnifiedLabelCardProps) {
  if (
    (kind === "keep_fix_drop" || kind === "assigned_card") &&
    isGameCardLabelFace({
      prompt,
      source: "source" in card ? card.source : undefined,
      category: "category" in card ? card.category : undefined,
    })
  ) {
    return (
      <PlayableGameLabelCard
        prompt={prompt}
        card={card as KeepFixDropCardData}
        itemKey={itemKey}
      />
    );
  }

  if (isDiscoverSourceFace(kind, card)) {
    return <DiscoverFaceLabelCard prompt={prompt} card={card as KeepFixDropCardData} />;
  }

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
      {(kind === "assigned_card" ||
        kind === "keep_fix_drop" ||
        kind === "discover_single" ||
        kind === "grouping_judge") && (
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

type GameFaceMode = "binary" | "versus" | "leader" | "side" | "four" | "chance" | "plain";

function isMetaPromptRow(row: ReaderCardRow): boolean {
  const lower = row.label.trim().toLowerCase();
  return lower === "the answer" || lower === "what the player does";
}

function classifyGameCard(card: KeepFixDropCardData): {
  mode: GameFaceMode;
  options: ReaderCardRow[];
  fourOptions: number[];
  singleAnswerPercent: number | null;
} {
  const rows = card.preview_rows ?? [];
  const metaActionRow = rows.find((r) => r.label.trim().toLowerCase() === "what the player does");
  const answerRow = rows.find((r) => r.label.trim().toLowerCase() === "the answer");
  const optionRows = rows.filter((r) => !isMetaPromptRow(r));
  const actionText = (metaActionRow?.display_value ?? "").trim();
  const singleAnswerPercent = typeof answerRow?.percent === "number" ? answerRow.percent : null;

  if (optionRows.length === 0) {
    const pctMatches = Array.from(actionText.matchAll(/(\d+)\s*%/g), (m) => Number(m[1]));
    if (pctMatches.length >= 2 && pctMatches.length <= 4) {
      return {
        mode: "four",
        options: [],
        fourOptions: pctMatches,
        singleAnswerPercent,
      };
    }
    if (/slide\s*0/i.test(actionText)) {
      return {
        mode: "chance",
        options: [],
        fourOptions: [],
        singleAnswerPercent,
      };
    }
    if (singleAnswerPercent !== null) {
      return {
        mode: "side",
        options: [],
        fourOptions: [],
        singleAnswerPercent,
      };
    }
    return {
      mode: "plain",
      options: [],
      fourOptions: [],
      singleAnswerPercent: null,
    };
  }
  if (card.layout === "binary" && optionRows.length >= 2) {
    return { mode: "binary", options: optionRows, fourOptions: [], singleAnswerPercent: null };
  }
  if (optionRows.length === 2) {
    return { mode: "versus", options: optionRows, fourOptions: [], singleAnswerPercent: null };
  }
  if (optionRows.length >= 3) {
    return { mode: "leader", options: optionRows, fourOptions: [], singleAnswerPercent: null };
  }
  const singlePct =
    typeof optionRows[0]?.percent === "number" ? optionRows[0].percent : singleAnswerPercent;
  if (/slide\s*0/i.test(actionText)) {
    return { mode: "chance", options: optionRows, fourOptions: [], singleAnswerPercent: singlePct };
  }
  if (singlePct !== null) {
    return { mode: "side", options: optionRows, fourOptions: [], singleAnswerPercent: singlePct };
  }
  return { mode: "plain", options: optionRows, fourOptions: [], singleAnswerPercent: null };
}

type ActiveChoice = number | "below" | "above" | "slider" | null;

function PlayableGameLabelCard({
  prompt,
  card,
  itemKey,
}: {
  prompt: string;
  card: KeepFixDropCardData;
  itemKey?: string;
}) {
  const rows = card.preview_rows ?? [];
  const resetKey = JSON.stringify([
    itemKey ?? "",
    prompt,
    card.source ?? "",
    card.category,
    card.date_line,
    card.title,
    card.headline ?? "",
    card.layout ?? "",
    card.footer_note ?? "",
    card.probability_text ?? "",
    card.issue_context ?? "",
    card.outcomes ?? [],
    card.what_to_check ?? [],
    rows.map((r) => [r.label, r.percent ?? null, r.display_value ?? null]),
  ]);

  const [playState, setPlayState] = useState<{
    key: string;
    choice: ActiveChoice;
    peeked: boolean;
    sliderValue: number;
  }>({ key: resetKey, choice: null, peeked: false, sliderValue: 50 });

  const selectedChoice: ActiveChoice = playState.key === resetKey ? playState.choice : null;
  const peeked = playState.key === resetKey ? playState.peeked : false;
  const sliderValue = playState.key === resetKey ? playState.sliderValue : 50;

  const setChoice = (choice: ActiveChoice) => {
    setPlayState((prev) => ({
      key: resetKey,
      choice,
      peeked: false,
      sliderValue: prev.key === resetKey ? prev.sliderValue : 50,
    }));
  };

  const setPeeked = (nextPeeked: boolean) => {
    setPlayState((prev) => ({
      key: resetKey,
      choice: null,
      peeked: nextPeeked,
      sliderValue: prev.key === resetKey ? prev.sliderValue : 50,
    }));
  };

  const setSliderValue = (nextValue: number) => {
    const clamped = Math.max(0, Math.min(100, Math.round(nextValue)));
    setPlayState((prev) => ({
      key: resetKey,
      choice: prev.key === resetKey ? prev.choice : null,
      peeked: prev.key === resetKey ? prev.peeked : false,
      sliderValue: clamped,
    }));
  };

  const { mode, options, fourOptions, singleAnswerPercent } = classifyGameCard(card);
  const hasHeadline = Boolean(card.headline && card.headline.trim());
  const primaryLine = hasHeadline ? card.headline! : card.title;
  const secondaryLine = hasHeadline ? card.title : null;
  const formattedDate = formatLabelCardEyebrowDate(card.date_line);
  const emoji = categoryEmoji(card.category);
  const topBorder = categoryTopBorder(card.category);

  const allOptionsNumeric =
    options.length >= 2 && options.every((o) => typeof o.percent === "number");
  let bestOptionIdx = 0;
  if (allOptionsNumeric) {
    options.forEach((opt, idx) => {
      if ((opt.percent as number) > (options[bestOptionIdx].percent as number)) {
        bestOptionIdx = idx;
      }
    });
  }

  const revealRows: Array<{ label: string; percent: number | null; display_value?: string | null; isWinner: boolean }> =
    mode === "side" || mode === "four" || mode === "chance"
      ? singleAnswerPercent !== null
        ? [{ label: "The world says", percent: singleAnswerPercent, isWinner: true }]
        : []
      : mode === "plain"
        ? []
        : options
            .map((row, idx) => ({
              label: row.label,
              percent: typeof row.percent === "number" ? row.percent : null,
              display_value: "display_value" in row ? row.display_value : null,
              isWinner: allOptionsNumeric && idx === bestOptionIdx,
            }))
            .sort((a, b) => {
              if (mode === "versus" || mode === "binary") return 0;
              return (b.percent ?? -1) - (a.percent ?? -1);
            });

  const hasRevealContent =
    revealRows.length > 0 || Boolean(card.footer_note && card.footer_note.trim());
  const isRevealed = hasRevealContent && (selectedChoice !== null || peeked);
  const played = selectedChoice !== null;

  let isRight: boolean | null = null;
  let sliderMiss: number | null = null;
  if (played) {
    if (mode === "side" && singleAnswerPercent !== null) {
      // Match frontend/lib/guess/engine.ts:84 — strictly > 50 is Above; <= 50 (incl. 50) is Below.
      isRight =
        (selectedChoice === "above" && singleAnswerPercent > 50) ||
        (selectedChoice === "below" && singleAnswerPercent <= 50);
    } else if (
      mode === "four" &&
      typeof selectedChoice === "number" &&
      singleAnswerPercent !== null &&
      fourOptions.includes(singleAnswerPercent)
    ) {
      isRight = fourOptions[selectedChoice] === singleAnswerPercent;
    } else if (mode === "chance" && selectedChoice === "slider" && singleAnswerPercent !== null) {
      sliderMiss = Math.abs(sliderValue - singleAnswerPercent);
    } else if (
      (mode === "versus" || mode === "leader" || mode === "binary") &&
      typeof selectedChoice === "number" &&
      allOptionsNumeric
    ) {
      // Match frontend/lib/guess/engine.ts:86-91 — first maximum wins ties.
      isRight = selectedChoice === bestOptionIdx;
    }
  }

  const tapBase =
    "min-h-[60px] min-w-0 w-full overflow-hidden rounded-3xl border-2 px-3 py-2.5 text-left transition-transform active:scale-95";
  const tapOff =
    "border-surface-border bg-surface-card text-text-primary hover:border-text-primary/40";

  return (
    <div data-testid="label-playable-game-card">
      <div className="mb-2 flex items-center justify-between gap-2 px-0.5">
        <h2 className="text-sm font-semibold leading-snug text-text-secondary-strong">
          {prompt}
        </h2>
        {hasRevealContent && (
          <button
            type="button"
            data-testid="label-card-peek-toggle"
            aria-pressed={peeked}
            onClick={() => {
              if (isRevealed) {
                setPeeked(false);
              } else {
                setPeeked(true);
              }
            }}
            className="shrink-0 rounded-full border border-surface-border bg-surface-card px-2.5 py-1 text-xs font-semibold text-text-secondary-strong transition-colors [@media(hover:hover)]:hover:bg-surface-elevated"
          >
            {isRevealed ? "Hide reveal" : "Peek reveal"}
          </button>
        )}
      </div>

      <article
        className={`overflow-hidden rounded-3xl border border-t-4 border-surface-border bg-surface-card p-4 shadow-sm ${topBorder}`}
      >
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <span className="inline-flex items-center gap-1.5 rounded-full bg-surface-elevated px-2.5 py-0.5 text-xs font-bold text-text-primary">
            <span aria-hidden="true">{emoji}</span>
            <span>{card.category || "Game"}</span>
          </span>
          {formattedDate && (
            <span className="text-xs font-medium text-text-secondary">{formattedDate}</span>
          )}
        </div>

        <h2 className="text-xl font-bold leading-snug text-text-primary [overflow-wrap:anywhere]">
          {primaryLine}
        </h2>
        {secondaryLine && secondaryLine.trim() && (
          <p className="mt-1 text-sm leading-snug text-text-secondary-strong [overflow-wrap:anywhere]">
            {secondaryLine}
          </p>
        )}

        {!isRevealed ? (
          mode !== "plain" && (
            <div className="mt-4" data-testid="label-game-front-face">
              {mode === "versus" && (
                <div className="space-y-1.5" data-testid="label-game-versus">
                  {options.map((opt, idx) => (
                    <div key={`${opt.label}-${idx}`}>
                      {idx === 1 && (
                        <div
                          className="py-0.5 text-center text-sm font-black uppercase tracking-wide text-text-secondary"
                          aria-hidden="true"
                        >
                          or
                        </div>
                      )}
                      <button
                        type="button"
                        data-testid={`label-game-option-${idx}`}
                        onClick={() => setChoice(idx)}
                        className={`${tapBase} ${tapOff}`}
                      >
                        <span className="block min-w-0 break-words text-base font-black leading-snug [overflow-wrap:anywhere]">
                          {opt.label}
                        </span>
                      </button>
                    </div>
                  ))}
                </div>
              )}

              {mode === "leader" && (
                <div className="grid grid-cols-2 gap-2" data-testid="label-game-leader">
                  {options.map((opt, idx) => (
                    <button
                      key={`${opt.label}-${idx}`}
                      type="button"
                      data-testid={`label-game-option-${idx}`}
                      onClick={() => setChoice(idx)}
                      className={`${tapBase} ${tapOff} text-center`}
                    >
                      <span className="block min-w-0 break-words text-sm font-black leading-tight [overflow-wrap:anywhere]">
                        {opt.label}
                      </span>
                    </button>
                  ))}
                </div>
              )}

              {mode === "binary" && (
                <div className="grid grid-cols-2 gap-2" data-testid="label-game-binary">
                  {options.map((opt, idx) => (
                    <button
                      key={`${opt.label}-${idx}`}
                      type="button"
                      data-testid={`label-game-option-${idx}`}
                      onClick={() => setChoice(idx)}
                      className={`${tapBase} ${tapOff} text-center`}
                    >
                      <span className="block min-w-0 break-words text-base font-black leading-tight [overflow-wrap:anywhere]">
                        {opt.label}
                      </span>
                    </button>
                  ))}
                </div>
              )}

              {mode === "four" && (
                <div className="space-y-2" data-testid="label-game-four">
                  <div className="grid grid-cols-4 gap-1.5">
                    {fourOptions.map((pct, idx) => (
                      <button
                        key={`${pct}-${idx}`}
                        type="button"
                        data-testid={`label-game-four-option-${idx}`}
                        onClick={() => setChoice(idx)}
                        className={`${tapBase} ${tapOff} px-1.5 text-center`}
                      >
                        <span className="block text-lg font-black tabular-nums">{pct}%</span>
                      </button>
                    ))}
                  </div>
                  <p className="text-center text-xs font-semibold text-text-secondary">
                    One of these four is what the world says.
                  </p>
                </div>
              )}

              {mode === "chance" && (
                <div className="space-y-2.5" data-testid="label-game-chance">
                  <div className="flex items-center justify-between gap-2">
                    <button
                      type="button"
                      aria-label="Down 5"
                      onClick={() => setSliderValue(sliderValue - 5)}
                      className="min-h-[44px] min-w-[44px] rounded-2xl border-2 border-surface-border bg-surface-card text-sm font-black text-text-primary active:scale-95"
                    >
                      −5
                    </button>
                    <div
                      data-testid="label-game-slider-value"
                      className="text-4xl font-black tabular-nums text-text-primary"
                    >
                      {sliderValue}%
                    </div>
                    <button
                      type="button"
                      aria-label="Up 5"
                      onClick={() => setSliderValue(sliderValue + 5)}
                      className="min-h-[44px] min-w-[44px] rounded-2xl border-2 border-surface-border bg-surface-card text-sm font-black text-text-primary active:scale-95"
                    >
                      +5
                    </button>
                  </div>
                  <input
                    type="range"
                    min={0}
                    max={100}
                    step={1}
                    value={sliderValue}
                    onChange={(e) => setSliderValue(Number(e.target.value))}
                    aria-label="Your guess"
                    data-testid="label-game-slider"
                    className="h-10 w-full touch-none accent-accent-brand"
                  />
                  <div className="flex justify-between text-xs font-semibold text-text-secondary">
                    <span>0% never</span>
                    <span>50% even chance</span>
                    <span>100% certain</span>
                  </div>
                  <button
                    type="button"
                    data-testid="label-game-slider-lock"
                    onClick={() => setChoice("slider")}
                    className="min-h-[48px] w-full rounded-2xl bg-text-primary px-4 py-2 text-sm font-black text-white active:scale-95"
                  >
                    Lock in
                  </button>
                </div>
              )}

              {mode === "side" && (
                <div className="grid grid-cols-2 gap-2" data-testid="label-game-side">
                  <button
                    type="button"
                    data-testid="label-game-side-below"
                    onClick={() => setChoice("below")}
                    className={`${tapBase} ${tapOff} text-center`}
                  >
                    <span className="block text-base font-black">Below 50%</span>
                    <span className="block text-xs font-semibold text-text-secondary">
                      less likely than not
                    </span>
                  </button>
                  <button
                    type="button"
                    data-testid="label-game-side-above"
                    onClick={() => setChoice("above")}
                    className={`${tapBase} ${tapOff} text-center`}
                  >
                    <span className="block text-base font-black">Above 50%</span>
                    <span className="block text-xs font-semibold text-text-secondary">
                      more likely than not
                    </span>
                  </button>
                </div>
              )}
            </div>
          )
        ) : (
          <div className="mt-4 space-y-3" data-testid="label-game-reveal-face">
            {played && isRight !== null && (
              <div
                className="flex items-center gap-2 text-base font-black text-text-primary"
                data-testid="label-game-verdict"
                data-outcome={isRight ? "right" : "wrong"}
              >
                <VerdictCircleMark
                  outcome={isRight ? "right" : "wrong"}
                  testId="label-game-verdict-mark"
                />
                <span>{isRight ? "Right call" : "Missed"}</span>
              </div>
            )}

            {played && mode === "chance" && sliderMiss !== null && (
              <div
                className="text-base font-black text-text-primary"
                data-testid="label-game-slider-miss"
              >
                {sliderMiss === 0 ? "Exact!" : `${sliderMiss} points away`} · Your guess:{" "}
                <span className="tabular-nums">{sliderValue}%</span>
              </div>
            )}

            {revealRows.length > 0 && (
              <div className="space-y-2 rounded-2xl border border-surface-border bg-surface-deep p-3">
                {revealRows.map((row, idx) => (
                  <div key={`${row.label}-${idx}`} className="space-y-1">
                    <div className="flex items-center justify-between gap-2 text-sm">
                      <span
                        className={`min-w-0 break-words text-text-primary [overflow-wrap:anywhere] ${
                          row.isWinner ? "font-bold" : "font-medium"
                        }`}
                      >
                        {row.label}
                      </span>
                      <span className="shrink-0 font-black tabular-nums text-text-primary">
                        {row.percent !== null
                          ? formatCardPercent(row.percent)
                          : (row.display_value ?? "")}
                      </span>
                    </div>
                    {row.percent !== null && (
                      <div
                        aria-hidden="true"
                        className="h-2.5 w-full overflow-hidden rounded-full bg-surface-elevated"
                      >
                        <div
                          className={`h-full rounded-full ${
                            row.isWinner ? "bg-accent-brand" : "bg-text-muted"
                          }`}
                          style={{ width: `${Math.max(2, Math.min(100, row.percent))}%` }}
                        />
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}

            {card.footer_note && (
              <p
                data-testid="label-game-reveal-context"
                className="text-xs leading-relaxed text-text-secondary-strong [overflow-wrap:anywhere]"
              >
                {card.footer_note}
              </p>
            )}
          </div>
        )}
      </article>
    </div>
  );
}

function DiscoverFaceLabelCard({
  prompt,
  card,
}: {
  prompt: string;
  card: KeepFixDropCardData;
}) {
  const emoji = categoryEmoji(card.category);
  const topBorder = categoryTopBorder(card.category);
  const formattedDate = formatLabelCardEyebrowDate(card.date_line);
  const dateLabel =
    formattedDate && !/^(resolves|final|as it looked)/i.test(formattedDate)
      ? `Resolves ${formattedDate}`
      : formattedDate;
  // Match backend _card_render_fields(prompt_text, sub_text): headline holds the main question when present.
  const hasHeadline = Boolean(card.headline && card.headline.trim());
  const primaryQuestion = hasHeadline ? card.headline!.trim() : card.title;
  const secondarySubtext = hasHeadline ? card.title : null;
  const rows = card.preview_rows ?? [];
  const cardStyle: ReaderCardLayout = card.layout || "rows";
  const firstRow = rows[0];
  const secondRow = rows[1];

  return (
    <div data-testid="label-discover-face-card">
      <article
        className={`overflow-hidden rounded-2xl border border-t-4 border-surface-border bg-surface-card p-4 shadow-sm ${topBorder}`}
      >
        <div className="mb-2.5 flex flex-wrap items-center gap-2">
          <span className="inline-flex items-center gap-1.5 rounded-full bg-surface-elevated px-2.5 py-0.5 text-xs font-bold text-text-primary">
            <span aria-hidden="true">{emoji}</span>
            <span>{card.category || "Discover"}</span>
          </span>
          {dateLabel && (
            <span className="text-xs font-medium text-text-secondary">{dateLabel}</span>
          )}
        </div>

        <h2 className="text-lg font-bold leading-snug text-text-primary [overflow-wrap:anywhere]">
          {primaryQuestion}
        </h2>
        {secondarySubtext && secondarySubtext.trim() && (
          <p className="mt-1 text-sm leading-snug text-text-secondary-strong [overflow-wrap:anywhere]">
            {secondarySubtext}
          </p>
        )}

        {cardStyle === "binary" && firstRow && (
          <div className="mt-3.5 space-y-1.5">
            {typeof firstRow.percent === "number" ? (
              <>
                <div className="flex flex-wrap items-baseline justify-between gap-x-2 gap-y-1">
                  <div className="flex min-w-0 flex-wrap items-baseline gap-x-1.5">
                    <span className="text-2xl font-black tabular-nums text-text-primary">
                      {formatCardPercent(firstRow.percent)}
                    </span>
                    <span className="min-w-0 break-words text-sm font-semibold text-text-secondary-strong [overflow-wrap:anywhere]">
                      {firstRow.label}
                    </span>
                  </div>
                  {secondRow && typeof secondRow.percent === "number" && (
                    <span className="min-w-0 break-words text-sm font-semibold tabular-nums text-text-secondary [overflow-wrap:anywhere]">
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
                {rows.map((r, idx) => (
                  <div
                    key={`${idx}:${r.label}`}
                    className="flex min-w-0 flex-1 items-center justify-between gap-1 rounded-lg border border-surface-border bg-surface-deep px-2.5 py-1.5 text-xs font-semibold text-text-primary"
                  >
                    <span className="min-w-0 break-words [overflow-wrap:anywhere]">{r.label}</span>
                    <span className="shrink-0">{r.display_value ?? ""}</span>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        {(cardStyle === "rows" || cardStyle === "bars") && rows.length > 0 && (
          <div className="mt-3.5 space-y-1.5">
            {rows.map((r, idx) => (
              <div
                key={`${idx}:${r.label}`}
                className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-2 rounded-lg border border-surface-border/70 bg-surface-deep px-2.5 py-1.5"
              >
                <span className="min-w-0 break-words text-sm font-medium text-text-primary [overflow-wrap:anywhere]">
                  {r.label}
                </span>
                {rowFill(r) !== null ? (
                  <QuietFillPercentBox percent={rowFill(r)} tone="emerald">
                    <span className="text-xs font-semibold tabular-nums text-text-primary">
                      {rowText(r)}
                    </span>
                  </QuietFillPercentBox>
                ) : (
                  <span className="inline-flex min-w-[3.5rem] justify-end rounded-md border border-surface-border bg-surface-elevated px-2 py-0.5 text-xs font-semibold tabular-nums text-text-primary">
                    {rowText(r)}
                  </span>
                )}
                {cardStyle === "bars" && rowFill(r) !== null && (
                  <span
                    aria-hidden="true"
                    className="col-span-2 h-1.5 overflow-hidden rounded-full bg-surface-elevated"
                  >
                    <span
                      className="block h-full rounded-full bg-accent-brand"
                      style={{ width: `${Math.max(0, Math.min(rowFill(r) ?? 0, 100))}%` }}
                    />
                  </span>
                )}
              </div>
            ))}
          </div>
        )}

        {card.footer_note && (
          <p className="mt-3 text-xs font-medium text-text-secondary-strong [overflow-wrap:anywhere]">
            {card.footer_note}
          </p>
        )}
      </article>

      {prompt && (
        <p className="mt-2 px-1 text-xs font-medium text-text-secondary">{prompt}</p>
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
              {rows.map((r, idx) => (
                <div
                  key={`${idx}:${r.label}`}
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
          {rows.map((r, idx) => (
            <div
              key={`${idx}:${r.label}`}
              className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-2 rounded-lg border border-surface-border/70 bg-surface-card px-2.5 py-1.5"
            >
              <span className="text-sm font-medium text-text-primary [overflow-wrap:anywhere]">
                {r.label}
              </span>
              {rowFill(r) !== null ? (
                <QuietFillPercentBox percent={rowFill(r)} tone="emerald">
                  <span className="text-xs font-semibold tabular-nums text-text-primary">
                    {rowText(r)}
                  </span>
                </QuietFillPercentBox>
              ) : (
                <span className="inline-flex min-w-[3.5rem] justify-end rounded-md border border-surface-border bg-surface-elevated px-2 py-0.5 text-xs font-semibold tabular-nums text-text-primary">
                  {rowText(r)}
                </span>
              )}
              {cardStyle === "bars" && rowFill(r) !== null && (
                <span
                  aria-hidden="true"
                  className="col-span-2 h-1.5 overflow-hidden rounded-full bg-surface-elevated"
                >
                  <span
                    className="block h-full rounded-full bg-accent-brand"
                    style={{ width: `${Math.max(0, Math.min(rowFill(r) ?? 0, 100))}%` }}
                  />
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
