/* eslint-disable @next/next/no-img-element */
import React from "react";

import { BRAND_CLEAR_MARK_DATA_URI } from "@/lib/og/brandClearMarkDataUri";

import type { PackCard } from "./types";

export const GUESS_IMAGE_WIDTH = 1200;
export const GUESS_IMAGE_HEIGHT = 630;

export interface GuessShareCardImageProps {
  halfSentences: [string, string, string] | null;
  challengeName: string | null;
  challengeScore: number | null;
}

const FALLBACK_ROWS: readonly string[] = [
  "Fifteen cards a day",
  "What the world thinks",
  "See how close you get",
];

/**
 * Decision 642: B — Take 3 /guess social share card with `"?%"` at the right
 * of each half-sentence, supporting both plain and challenge (`n`/`s`) forms.
 */
export function renderGuessShareCard({
  halfSentences,
  challengeName,
  challengeScore,
}: GuessShareCardImageProps): React.ReactElement {
  const withChallenge = challengeScore !== null;
  const rows = halfSentences ?? FALLBACK_ROWS;
  const showRightMarks = halfSentences !== null;
  const challengeLeft =
    challengeName !== null
      ? `${challengeName} \u00B7 ${challengeScore}`
      : `Score ${challengeScore}`;

  return (
    <div
      style={{
        width: "100%",
        height: "100%",
        display: "flex",
        flexDirection: "column",
        justifyContent: "space-between",
        padding: withChallenge ? "28px 46px" : "34px 48px",
        background: "#ffffff",
        fontFamily: "Inter, Arial, sans-serif",
      }}
    >
      <div
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          width: "100%",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 14 }}>
          <img
            src={BRAND_CLEAR_MARK_DATA_URI}
            alt=""
            width={58}
            height={58}
          />
          <span
            style={{
              fontSize: 56,
              fontWeight: 900,
              color: "#0f172a",
              letterSpacing: "-0.02em",
              lineHeight: 1.0,
            }}
          >
            Bain Luck
          </span>
        </div>
        <span
          style={{
            fontSize: 56,
            fontWeight: 700,
            color: "#475569",
            letterSpacing: "-0.02em",
            lineHeight: 1.0,
          }}
        >
          No betting.
        </span>
      </div>

      {withChallenge ? (
        <div
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            width: "100%",
            padding: "14px 28px 16px",
            borderRadius: 20,
            background: "#e0f2fe",
            border: "3px solid #38bdf8",
          }}
        >
          <span
            style={{
              fontSize: 56,
              fontWeight: 700,
              color: "#0f172a",
              letterSpacing: "-0.02em",
              lineHeight: 1.0,
            }}
          >
            {challengeLeft}
          </span>
          <span
            style={{
              fontSize: 56,
              fontWeight: 700,
              color: "#0369a1",
              letterSpacing: "-0.02em",
              lineHeight: 1.0,
            }}
          >
            Can you beat it?
          </span>
        </div>
      ) : (
        <div
          style={{
            display: "flex",
            fontSize: 64,
            fontWeight: 900,
            color: "#0f172a",
            letterSpacing: "-0.025em",
            lineHeight: 1.0,
          }}
        >
          Oddly Fun
        </div>
      )}

      <div
        style={{
          display: "flex",
          flexDirection: "column",
          width: "100%",
          gap: withChallenge ? 12 : 16,
        }}
      >
        {rows.map((label, idx) => (
          <div
            key={`${idx}-${label}`}
            style={{
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              width: "100%",
              paddingTop: idx === 0 ? 12 : 14,
              borderTop: "3px solid #e2e8f0",
            }}
          >
            <span
              style={{
                fontSize: 58,
                fontWeight: 700,
                color: "#0f172a",
                letterSpacing: "-0.02em",
                lineHeight: 1.08,
              }}
            >
              {label}
            </span>
            {showRightMarks && (
              <span
                style={{
                  fontSize: 58,
                  fontWeight: 900,
                  color: "#0369a1",
                  lineHeight: 1.08,
                }}
              >
                ?%
              </span>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}

/**
 * All that the picture of one sent card may show. `words` are the card's own, `names` what there is to
 * choose between. `ask` is what is asked about words that would read as news by themselves. The picture is
 * drawn from this and never from a card, so it has no way to show the answer, a percentage beside a name,
 * or the four numbers somebody is about to pick from.
 */
export interface ChallengeWords {
  kind: PackCard["kind"];
  words: string;
  ask: string | null;
  names: string[];
}

export function challengeWords(card: PackCard): ChallengeWords {
  const named = card.kind === "versus" || card.kind === "leader" ? card.options.map((option) => option.label.trim()) : [];
  // Four names in the pack's own order would say where the answer is to anyone who has seen a few.
  const names = card.kind === "leader" ? named.sort((a, b) => a.localeCompare(b, "en")) : named;
  const words = card.prompt.trim();
  const tellsNews = card.kind === "side" || card.kind === "four" || (card.kind === "chance" && !words.endsWith("?"));
  return { kind: card.kind, words, ask: tellsNews ? "What's the chance?" : null, names };
}

/** The space between the two bands for the card's own words, and the lines it is filled with. */
const ROOM = { width: 1104, height: 396, gap: 14 };
/** How tall a line is for its size, and what the first needs over it for the mark on a "Š" and the last
 *  under it for the tail of a "y". */
const LINE = 1.14;
const MARK = 0.12;
const TAIL = 0.1;
const AROUND = MARK + TAIL;
/** The size of `ask`, under the card's own words. */
const ASK = 64;
/** What a name's box adds around its text, and the gap between two boxes. */
const BOX = { across: 60, down: 24, gap: 12 };

/** How wide a word is for its size, and no less: most letters, then what a capital and an "m" or a "w" add. */
const widthOf = (word: string): number =>
  word.length * 0.6 + (word.match(/\p{Lu}/gu) ?? []).length * 0.15 + (word.match(/[mw]/gi) ?? []).length * 0.3;

/** The lines some words take. */
function linesFor(words: string, size: number, width: number): number {
  let lines = 1;
  let used = 0;
  for (const word of words.split(" ")) {
    const wide = widthOf(word) * size;
    if (used > 0 && used + wide > width) {
      lines += 1;
      used = 0;
    }
    used += wide + size * 0.26;
  }
  return lines;
}

/** A word wider than its box has nowhere to break, and would be cut off at the edge. */
const everyWordFits = (words: string, size: number, width: number): boolean =>
  words.split(" ").every((word) => widthOf(word) * size <= width);

/**
 * No font is loaded, so weight changes nothing here: size, color and space say what matters. Most
 * people see the picture about 300 px wide in a message, so the type is the largest that fits: a short
 * card fills the space, and the longest there can be still has two lines for each name.
 */
function challengeSizes({ words, ask, names }: ChallengeWords): { words: number; lines: number; names: number } {
  const across = names.length > 2 ? 2 : 1;
  const nameWidth = (across === 2 ? 546 : ROOM.width) - BOX.across;
  const rows = Math.ceil(names.length / across);
  const height = ROOM.height - (ask === null ? 0 : (LINE + AROUND) * ASK + ROOM.gap);
  const fit = (size: number) => {
    const prompt = names.length === 0 ? size : Math.max(40, Math.round(size * 0.85));
    const nameLines = Math.max(0, ...names.map((name) => linesFor(name, size, nameWidth)));
    const boxes = rows * ((Math.min(nameLines, 2) * LINE + AROUND) * size + BOX.down) + Math.max(0, rows - 1) * BOX.gap + (rows > 0 ? ROOM.gap : 0);
    const lines = Math.floor(((height - boxes) / prompt - AROUND) / LINE);
    const whole = everyWordFits(words, prompt, ROOM.width) && names.every((name) => everyWordFits(name, size, nameWidth));
    return { fits: whole && nameLines <= 2 && linesFor(words, prompt, ROOM.width) <= lines, words: prompt, lines: Math.max(1, lines), names: size };
  };
  let size = names.length === 0 ? 132 : 84;
  while (size > 34 && !fit(size).fits) size -= 2;
  return fit(size);
}

/** Long words end in an ellipsis rather than run into what is under them. The font's own line is already `LINE` tall. */
const text = (size: number, lines: number): React.CSSProperties => ({
  display: "block",
  overflow: "hidden",
  lineClamp: lines,
  fontSize: size,
  lineHeight: 1,
  wordBreak: "break-word",
  paddingTop: Math.round(size * MARK),
  paddingBottom: Math.round(size * TAIL),
});

/** The picture for one card sent to a friend (#15273): the card's own words, and nothing that answers it. */
export function renderQuestionShareCard(challenge: ChallengeWords): React.ReactElement {
  const { words, ask, names } = challenge;
  const size = challengeSizes(challenge);
  return (
    <div
      style={{
        width: "100%",
        height: "100%",
        display: "flex",
        flexDirection: "column",
        background: "#ffffff",
        fontFamily: "Inter, Arial, sans-serif",
        color: "#0f172a",
        letterSpacing: "-0.02em",
      }}
    >
      <div
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          width: "100%",
          padding: "18px 48px",
          background: "#0f172a",
          color: "#ffffff",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 18 }}>
          <div style={{ display: "flex", padding: 6, borderRadius: 18, background: "#ffffff" }}>
            <img src={BRAND_CLEAR_MARK_DATA_URI} alt="" width={60} height={60} />
          </div>
          <span style={{ fontSize: 58, lineHeight: 1.0 }}>Oddly Fun</span>
        </div>
        <span style={{ fontSize: 42, color: "#bae6fd", lineHeight: 1.0 }}>Free daily game</span>
      </div>
      <div
        style={{
          display: "flex",
          flexDirection: "column",
          flexGrow: 1,
          justifyContent: "center",
          width: "100%",
          gap: ROOM.gap,
          padding: "0 48px",
        }}
      >
        <div style={text(size.words, size.lines)}>{words}</div>
        {ask !== null && <div style={{ ...text(ASK, 1), color: "#0369a1" }}>{ask}</div>}
        {names.length > 0 && (
          <div style={{ display: "flex", flexWrap: "wrap", width: "100%", gap: BOX.gap }}>
            {names.map((name) => (
              <div
                key={name}
                style={{
                  display: "flex",
                  alignItems: "center",
                  width: names.length > 2 ? 546 : "100%",
                  padding: "8px 26px",
                  borderRadius: 24,
                  border: "4px solid #0369a1",
                  background: "#f0f9ff",
                }}
              >
                <div style={text(size.names, 2)}>{name}</div>
              </div>
            ))}
          </div>
        )}
      </div>
      <div style={{ display: "flex", justifyContent: "center", width: "100%", padding: "24px 0", background: "#0369a1" }}>
        <span style={{ fontSize: 42, color: "#ffffff", lineHeight: 1.0 }}>My call is locked. Make yours before you see the number.</span>
      </div>
    </div>
  );
}
