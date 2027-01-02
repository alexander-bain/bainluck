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
 * choose between. The picture is drawn from this and never from a card, so it has no way to show the
 * answer, a percentage beside a name, or the four numbers somebody is about to pick from.
 */
export interface ChallengeWords {
  kind: PackCard["kind"];
  words: string;
  names: string[];
}

export function challengeWords(card: PackCard): ChallengeWords {
  const named = card.kind === "versus" || card.kind === "leader" ? card.options.map((option) => option.label.trim()) : [];
  // Four names in the pack's own order would say where the answer is to anyone who has seen a few.
  const names = card.kind === "leader" ? named.sort((a, b) => a.localeCompare(b, "en")) : named;
  return { kind: card.kind, words: card.prompt.trim(), names };
}

/**
 * No font is loaded, so weight changes nothing here: size, color and space say what matters. The
 * smallest sizes hold the longest card there can be: three lines of words over names of two lines each.
 */
function challengeSizes({ words, names }: ChallengeWords): { words: number; lines: number; names: number } {
  const longestName = Math.max(0, ...names.map((name) => name.length));
  const longWords = words.length > 50;
  if (names.length > 2) return { words: longWords ? 40 : 54, lines: 3, names: longWords || longestName > 26 ? 34 : 44 };
  if (names.length > 0) {
    const roomy = longestName > 60 ? 38 : longestName > 30 ? 48 : 60;
    return { words: longWords ? 40 : 50, lines: 3, names: longWords ? 34 : roomy };
  }
  return { words: words.length > 80 ? 62 : words.length > 45 ? 80 : 96, lines: words.length > 80 ? 5 : 4, names: 0 };
}

/** Long words end in an ellipsis rather than run into what is under them. */
const clamp = (lines: number): React.CSSProperties => ({ display: "block", overflow: "hidden", lineClamp: lines });

/** The picture for one card sent to a friend (#15273): the card's own words, and nothing that answers it. */
export function renderQuestionShareCard(challenge: ChallengeWords): React.ReactElement {
  const { words, names } = challenge;
  const size = challengeSizes(challenge);
  const four = names.length > 2;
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
          padding: "22px 48px",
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
        <span style={{ fontSize: 38, color: "#bae6fd", lineHeight: 1.0 }}>Free daily game</span>
      </div>
      <div
        style={{
          display: "flex",
          flexDirection: "column",
          flexGrow: 1,
          justifyContent: "space-between",
          width: "100%",
          padding: "24px 48px 28px",
        }}
      >
        <div style={{ display: "flex", flexDirection: "column", flexGrow: 1, justifyContent: "center", width: "100%", gap: 14 }}>
          <div style={{ ...clamp(size.lines), fontSize: size.words, lineHeight: 1.14 }}>{words}</div>
          {names.length > 0 && (
            <div style={{ display: "flex", flexWrap: "wrap", width: "100%", gap: 12 }}>
              {names.map((name) => (
                <div
                  key={name}
                  style={{
                    display: "flex",
                    alignItems: "center",
                    width: four ? 546 : "100%",
                    padding: "8px 26px",
                    borderRadius: 24,
                    border: "4px solid #0369a1",
                    background: "#f0f9ff",
                  }}
                >
                  <div style={{ ...clamp(2), fontSize: size.names, lineHeight: 1.14 }}>{name}</div>
                </div>
              ))}
            </div>
          )}
        </div>
        <span style={{ marginTop: 16, fontSize: 38, color: "#0369a1", lineHeight: 1.0 }}>
          My call is locked. Make yours before you see the number.
        </span>
      </div>
    </div>
  );
}
