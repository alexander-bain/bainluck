/* eslint-disable @next/next/no-img-element */
import React from "react";

import { BRAND_CLEAR_MARK_DATA_URI } from "@/lib/og/brandClearMarkDataUri";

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
          Guess the chance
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
