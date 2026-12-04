/* eslint-disable @next/next/no-img-element */
import { ImageResponse } from "next/og";
import { BRAND_CLEAR_MARK_DATA_URI } from "@/lib/og/brandClearMarkDataUri";

export const runtime = "edge";
export const alt = "Guess the Chance — 15 cards on Bain Luck. No betting.";
export const size = { width: 1200, height: 630 };
export const contentType = "image/png";

export default function Image() {
  return new ImageResponse(
    (
      <div
        style={{
          width: "100%",
          height: "100%",
          display: "flex",
          justifyContent: "space-between",
          alignItems: "stretch",
          padding: "58px 72px",
          background: "#f8fafc",
          color: "#111827",
          fontFamily: "Inter, Arial, sans-serif",
        }}
      >
        <div
          style={{
            display: "flex",
            flexDirection: "column",
            justifyContent: "space-between",
            width: 570,
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: 14 }}>
            <img
              src={BRAND_CLEAR_MARK_DATA_URI}
              alt=""
              width={48}
              height={48}
            />
            <div style={{ display: "flex", fontSize: 34, fontWeight: 800, color: "#111827" }}>
              Bain Luck
            </div>
          </div>

          <div style={{ display: "flex", flexDirection: "column", gap: 20 }}>
            <div style={{ display: "flex" }}>
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "center",
                  padding: "8px 22px",
                  borderRadius: 999,
                  background: "#e0f2fe",
                  border: "2px solid #bae6fd",
                  color: "#0369a1",
                  fontSize: 22,
                  fontWeight: 700,
                }}
              >
                15 cards
              </div>
            </div>

            <div
              style={{
                display: "flex",
                flexDirection: "column",
                fontSize: 70,
                fontWeight: 900,
                lineHeight: 1.05,
                color: "#111827",
              }}
            >
              <span>Guess the</span>
              <span>Chance</span>
            </div>

            <div
              style={{
                display: "flex",
                flexDirection: "column",
                gap: 6,
                fontSize: 26,
                color: "#475569",
                lineHeight: 1.32,
              }}
            >
              <span>Guess what the world thinks will happen.</span>
              <span>See how close you get. No betting.</span>
            </div>
          </div>

          <div style={{ display: "flex", fontSize: 23, color: "#64748b", fontWeight: 500 }}>
            bainluck.com/guess
          </div>
        </div>

        <div
          style={{
            display: "flex",
            position: "relative",
            width: 452,
            height: 492,
            alignSelf: "center",
          }}
        >
          <div
            style={{
              display: "flex",
              position: "absolute",
              left: 52,
              top: 10,
              width: 386,
              height: 382,
              borderRadius: 26,
              background: "#f1f5f9",
              border: "2px solid #cbd5e1",
            }}
          />
          <div
            style={{
              display: "flex",
              position: "absolute",
              left: 28,
              top: 32,
              width: 386,
              height: 382,
              borderRadius: 26,
              background: "#f8fafc",
              border: "2px solid #cbd5e1",
            }}
          />
          <div
            style={{
              display: "flex",
              flexDirection: "column",
              justifyContent: "space-between",
              position: "absolute",
              left: 4,
              top: 54,
              width: 386,
              height: 382,
              borderRadius: 26,
              background: "#ffffff",
              border: "3px solid #cbd5e1",
              padding: "32px 34px 36px",
            }}
          >
            <div style={{ display: "flex" }}>
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "center",
                  padding: "8px 18px",
                  borderRadius: 999,
                  background: "#f1f5f9",
                  border: "1px solid #e2e8f0",
                  fontSize: 18,
                  fontWeight: 700,
                  color: "#475569",
                  letterSpacing: "0.03em",
                }}
              >
                CARD 1 / 15
              </div>
            </div>

            <div style={{ display: "flex", justifyContent: "center", alignItems: "center" }}>
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "center",
                  width: 104,
                  height: 104,
                  borderRadius: 999,
                  background: "#eef2ff",
                  border: "3px solid #c7d2fe",
                  fontSize: 48,
                  fontWeight: 800,
                  color: "#3730a3",
                }}
              >
                ?
              </div>
            </div>

            <div style={{ display: "flex", flexDirection: "column", alignItems: "center", gap: 22 }}>
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  position: "relative",
                  width: 286,
                  height: 14,
                  borderRadius: 999,
                  background: "#e2e8f0",
                }}
              >
                <div
                  style={{
                    display: "flex",
                    width: 143,
                    height: 14,
                    borderRadius: 999,
                    background: "#0284c7",
                  }}
                />
                <div
                  style={{
                    display: "flex",
                    position: "absolute",
                    left: 129,
                    top: -8,
                    width: 30,
                    height: 30,
                    borderRadius: 999,
                    background: "#ffffff",
                    border: "4px solid #0284c7",
                  }}
                />
              </div>
              <div style={{ display: "flex", fontSize: 24, fontWeight: 700, color: "#334155" }}>
                What&apos;s the chance?
              </div>
            </div>
          </div>
        </div>
      </div>
    ),
    size,
  );
}
