/**
 * #13550 (363: A) — /grade/forms v2 blind pile-sort UI, copy, empty Pile 1,
 * Start over reset, and stale pre-fix row filtering tests.
 */
import fs from "node:fs";
import path from "node:path";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

jest.mock("next/navigation", () => ({
  useRouter: () => ({ push: jest.fn(), replace: jest.fn(), back: jest.fn() }),
  usePathname: () => "/grade/forms",
  useSearchParams: () => new URLSearchParams(),
}));

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

jest.mock("@/components/admin/AdminAuthProvider", () => ({
  __esModule: true,
  default: ({ children }: { children: React.ReactNode }) =>
    React.createElement(React.Fragment, null, children),
  useAdminAuth: () => ({
    secret: "test-secret",
    mode: "secret",
    email: null,
    clearSecret: jest.fn(),
  }),
}));

import formsDeck from "@/data/forms_blind_deck_public_2026_11_27.json";
import GradeFormsDeckPage from "@/app/grade/forms/page";
import {
  addEmptyPile,
  createInitialEmptyPiles,
  createPileWithCard,
  GRADE_FORMS_VALID_AFTER_ISO,
  isPostFixFormsJudgmentRow,
  moveCardToPilePreservingEmpty,
  pruneEmptyPilesForSave,
  removeCardPreservingEmptyPiles,
} from "@/lib/ranking/blindDeckGrade363a";

describe("#13550 (363: A) & #13551 — /grade/forms v2 pile sort", () => {
  test("renders Call 411 retirement notice linking to /grade/label without rendering deck cards", () => {
    const html = renderToStaticMarkup(React.createElement(GradeFormsDeckPage));
    const initial = createInitialEmptyPiles();
    expect(initial).toHaveLength(1);
    expect(initial[0].item_ids).toEqual([]);
    expect(formsDeck.forms).toHaveLength(11);

    expect(html).toContain("Forms pile sort retired");
    expect(html).toContain("Existing stored answers stay intact.");
    expect(html).toContain('href="/grade/label"');

    const forbiddenTokens = [
      "form_id",
      "display_name",
      "source_slug",
      "nominations",
      "mvp",
      "ladder",
      "scoreboard",
      "dated_tiles",
      "one_in_n",
      "casting_sheet",
      "anchor",
      "candidate",
      "kit-",
    ];
    for (const token of forbiddenTokens) {
      expect(html.toLowerCase()).not.toContain(token);
    }
  });

  test("preserves empty piles during edits and Start over, while pruning empty piles only on save", () => {
    const start = createInitialEmptyPiles();
    const pile1Id = start[0].pile_id;
    const withPile2 = addEmptyPile(start);
    expect(withPile2).toHaveLength(2);

    const movedToPile1 = moveCardToPilePreservingEmpty(withPile2, "card-a", pile1Id);
    expect(movedToPile1.find((p) => p.pile_id === pile1Id)?.item_ids).toEqual(["card-a"]);

    const pile2Id = withPile2[1].pile_id;
    const movedToPile2 = moveCardToPilePreservingEmpty(movedToPile1, "card-a", pile2Id);
    // Pile 1 stays visible (empty) rather than disappearing under the user's hands.
    expect(movedToPile2).toHaveLength(2);
    expect(movedToPile2.find((p) => p.pile_id === pile1Id)?.item_ids).toEqual([]);
    expect(movedToPile2.find((p) => p.pile_id === pile2Id)?.item_ids).toEqual(["card-a"]);

    const unsorted = removeCardPreservingEmptyPiles(movedToPile2, "card-a");
    expect(unsorted).toHaveLength(2);
    expect(unsorted.every((p) => p.item_ids.length === 0)).toBe(true);

    const withNew = createPileWithCard(movedToPile2, "card-b");
    const pruned = pruneEmptyPilesForSave(withNew);
    expect(pruned.every((p) => p.item_ids.length > 0)).toBe(true);
    expect(pruned.some((p) => p.pile_id === pile1Id)).toBe(false);
    expect(pruned.map((p) => p.item_ids).flat().sort()).toEqual(["card-a", "card-b"]);

    const reset = createInitialEmptyPiles();
    expect(reset).toHaveLength(1);
    expect(reset[0].item_ids).toEqual([]);
  });

  test("isPostFixFormsJudgmentRow ignores pre-fix or pre-reset saves without deleting them", () => {
    expect(GRADE_FORMS_VALID_AFTER_ISO).toBe("2026-11-24T22:00:00Z");

    const validPiles = [{ pile_id: "pile-1", label: "Pile 1", item_ids: ["f01"] }];
    // Pre-fix ui_version (v1 or omitted) even after cutoff -> ignored
    expect(
      isPostFixFormsJudgmentRow({
        created_at: "2026-11-24T23:00:00Z",
        label_metadata: { piles: validPiles, timestamp: "2026-11-24T23:00:00Z" },
      }),
    ).toBe(false);

    // Pre-cutoff row even with ui_version: 2 -> ignored
    expect(
      isPostFixFormsJudgmentRow({
        created_at: "2026-11-24T21:59:59Z",
        label_metadata: { ui_version: 2, piles: validPiles, timestamp: "2026-11-24T21:59:59Z" },
      }),
    ).toBe(false);

    // Post-cutoff ui_version: 2 row -> accepted when no newer reset
    expect(
      isPostFixFormsJudgmentRow({
        created_at: "2026-11-24T22:05:00Z",
        label_metadata: { ui_version: 2, piles: validPiles, timestamp: "2026-11-24T22:05:00Z" },
      }),
    ).toBe(true);

    // Same row is ignored once user clicked Start over at 22:10:00Z
    expect(
      isPostFixFormsJudgmentRow(
        {
          created_at: "2026-11-24T22:05:00Z",
          label_metadata: { ui_version: 2, piles: validPiles, timestamp: "2026-11-24T22:05:00Z" },
        },
        "2026-11-24T22:10:00Z",
      ),
    ).toBe(false);

    // A fresh save after Start over -> accepted
    expect(
      isPostFixFormsJudgmentRow(
        {
          created_at: "2026-11-24T22:11:00Z",
          label_metadata: {
            ui_version: 2,
            deck_id: "forms-blind-deck-2026-11-27",
            piles: validPiles,
            timestamp: "2026-11-24T22:11:00Z",
          },
        },
        "2026-11-24T22:10:00Z",
        "forms-blind-deck-2026-11-27",
      ),
    ).toBe(true);

    // Other deck_id (e.g. Nov 23 archive save) -> ignored for Nov 27 deck
    expect(
      isPostFixFormsJudgmentRow(
        {
          created_at: "2026-11-25T01:26:59Z",
          label_metadata: {
            ui_version: 2,
            deck_id: "forms-blind-deck-2026-11-23",
            piles: validPiles,
            timestamp: "2026-11-25T01:26:59Z",
          },
        },
        null,
        "forms-blind-deck-2026-11-27",
      ),
    ).toBe(false);

    // Voided runs (label === "void", meta.void === true, or meta.sort_state === "void") -> ignored
    expect(
      isPostFixFormsJudgmentRow(
        {
          label: "void",
          created_at: "2026-11-26T14:00:00Z",
          label_metadata: {
            ui_version: 2,
            deck_id: "forms-blind-deck-2026-11-27",
            piles: validPiles,
            timestamp: "2026-11-26T14:00:00Z",
          },
        },
        null,
        "forms-blind-deck-2026-11-27",
      ),
    ).toBe(false);
    expect(
      isPostFixFormsJudgmentRow(
        {
          label: "complete",
          created_at: "2026-11-26T14:00:00Z",
          label_metadata: {
            ui_version: 2,
            deck_id: "forms-blind-deck-2026-11-27",
            void: true,
            piles: validPiles,
            timestamp: "2026-11-26T14:00:00Z",
          },
        },
        null,
        "forms-blind-deck-2026-11-27",
      ),
    ).toBe(false);
    expect(
      isPostFixFormsJudgmentRow(
        {
          label: "complete",
          created_at: "2026-11-26T14:00:00Z",
          label_metadata: {
            ui_version: 2,
            deck_id: "forms-blind-deck-2026-11-27",
            sort_state: "void",
            piles: validPiles,
            timestamp: "2026-11-26T14:00:00Z",
          },
        },
        null,
        "forms-blind-deck-2026-11-27",
      ),
    ).toBe(false);
  });

  test("reviewer identity helper truncates emails to fit RankingJudgment reviewer VARCHAR(100)", () => {
    const {
      RANKING_REVIEWER_MAX_LEN,
      resolveGradingPostReviewer,
    } = require("@/lib/ranking/reviewerIdentity");
    expect(RANKING_REVIEWER_MAX_LEN).toBeLessThanOrEqual(100);
    expect(
      resolveGradingPostReviewer({
        mode: "account",
        accessLevel: "admin",
        email: `${"a".repeat(120)}@example.com`,
      })!.length,
    ).toBeLessThanOrEqual(100);
  });

  test("#13843 all 11 Friday deck cards are self-hosted under public/forms-deck-2026-11-27 with exact PNG dimensions", () => {
    const publicDir = path.resolve(__dirname, "../../public");
    expect(formsDeck.forms).toHaveLength(11);
    for (const card of formsDeck.forms) {
      expect(card.image_url).toMatch(/^\/forms-deck-2026-11-27\/card-\d{2}\.png$/);
      expect(card.image_url).not.toContain("raw.githubusercontent.com");
      const filePath = path.join(publicDir, card.image_url.replace(/^\//, ""));
      expect(fs.existsSync(filePath)).toBe(true);
      const buf = fs.readFileSync(filePath);
      expect(buf.toString("ascii", 1, 4)).toBe("PNG");
      expect(buf.readUInt32BE(16)).toBe(card.width_px);
      expect(buf.readUInt32BE(20)).toBe(card.height_px);
      expect(card.width_px).toBe(780);
    }
  });
});
