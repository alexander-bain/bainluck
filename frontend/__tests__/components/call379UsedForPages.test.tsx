/** @jest-environment jsdom */
import fs from "node:fs";
import path from "node:path";
import React, { act } from "react";
import { createRoot } from "react-dom/client";
import GradeUsedForNotice from "@/components/ranking/GradeUsedForNotice";
import {
  CALL379_USED_FOR_COPY,
  type GradeUsedForSurface,
} from "@/lib/ranking/usedForPurpose379";

(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

jest.mock("next/navigation", () => ({
  useRouter: () => ({ push: jest.fn(), replace: jest.fn(), back: jest.fn() }),
  usePathname: () => "/grade/screens",
  useSearchParams: () => new URLSearchParams(),
}));

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

const MOCK_AUTH = {
  secret: "tok-labeler",
  mode: "account" as const,
  email: "maya@example.com",
  displayName: "Maya",
  accessLevel: "owner" as const,
  clearSecret: jest.fn(),
};

jest.mock("@/components/admin/AdminAuthProvider", () => ({
  __esModule: true,
  default: ({ children }: { children: React.ReactNode }) =>
    React.createElement(React.Fragment, null, children),
  useAdminAuth: () => MOCK_AUTH,
}));

jest.mock("@/components/AuthProvider", () => ({
  __esModule: true,
  useOptionalAuthContext: () => null,
}));

import GameNuggetsDeckView from "@/components/admin/GameNuggetsDeckView";

async function flushEffects(rounds = 8) {
  for (let i = 0; i < rounds; i++) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

const TWELVE_SURFACES: Array<{ surface: GradeUsedForSurface; relPath: string | null }> = [
  { surface: "morning", relPath: "app/grade/page.tsx" },
  { surface: "pair", relPath: "app/grade/pair/page.tsx" },
  // Retired in Call 408 (/grade/groupings now points to /grade/label); keep notice copy covered below.
  { surface: "groupings", relPath: null },
  // Retired in Call 411 (frozen decks with ended markets shown as open); keep notice copy covered below.
  { surface: "containers", relPath: null },
  { surface: "containers_v2", relPath: "app/grade/containers-v2/page.tsx" },
  { surface: "forms", relPath: null },
  { surface: "game_nuggets", relPath: "components/admin/GameNuggetsDeckView.tsx" },
  { surface: "scout", relPath: "app/grade/scout/page.tsx" },
  { surface: "screens", relPath: null },
  { surface: "search", relPath: "components/admin/SearchEvalWorkspace.tsx" },
  { surface: "sets_v2", relPath: "app/grade/sets-v2/page.tsx" },
  { surface: "size_pairs", relPath: "app/grade/size-pairs/page.tsx" },
];

describe("Call 379 item 3 (#14562): all 12 website-only grading pages explain what answers are used for", () => {
  beforeAll(() => {
    window.scrollTo = jest.fn();
  });

  beforeEach(() => {
    window.localStorage.clear();
    jest.restoreAllMocks();
  });

  test("every one of the 12 surfaces defines one second-person sentence and renders it in GradeUsedForNotice", async () => {
    const entries = Object.entries(CALL379_USED_FOR_COPY) as Array<[GradeUsedForSurface, string]>;
    expect(entries).toHaveLength(12);

    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);

    try {
      for (const { surface, relPath } of TWELVE_SURFACES) {
        const sentence = CALL379_USED_FOR_COPY[surface];
        expect(sentence).toMatch(/^Your\b/);
        expect(sentence).not.toMatch(/[—–]/);
        expect(sentence.toLowerCase()).not.toContain("checksum");
        expect(sentence.toLowerCase()).not.toContain("judgments log");

        if (relPath) {
          const src = fs.readFileSync(path.resolve(__dirname, "../..", relPath), "utf8");
          expect(src).toContain(`surface="${surface}"`);
        }

        await act(async () => {
          root.render(<GradeUsedForNotice surface={surface} />);
        });
        const box = container.querySelector(`[data-testid="grade-used-for-${surface}"]`);
        expect(box).not.toBeNull();
        expect(box!.textContent).toContain("What these answers are used for");
        expect(box!.textContent).toContain(sentence);
      }
    } finally {
      await act(async () => {
        root.unmount();
      });
      container.remove();
    }
  });

  test("GameNuggets finish state displays its GradeUsedForNotice box", async () => {
    const container = document.createElement("div");
    document.body.appendChild(container);
    const root = createRoot(container);
    try {
      await act(async () => {
        root.render(
          <GameNuggetsDeckView
            deck={{
              slate_id: "gn-379",
              surface: "game_nuggets",
              games_count: 1,
              games: [
                {
                  event_id: 1,
                  home_team: "Owls",
                  away_team: "Hawks",
                  sport: "basketball_nba",
                  status: "scheduled",
                  commence_time: null,
                  nugget_count: 1,
                  graded_count: 1,
                },
              ],
              summary: {
                graded_count: 1,
                yes_count: 1,
                no_count: 0,
                repeat_rate: 1,
                target_rate: 0.75,
                meets_target: true,
              },
            }}
            grader="Maya"
            gamesById={{}}
            selectedGameIdx={0}
            loadingEventId={null}
            notice={null}
            error={null}
            gameError={null}
            notesByKey={{}}
            savingKey={null}
            onSelectGame={() => {}}
            onChangeNote={() => {}}
            onSubmitGrade={() => {}}
          />,
        );
      });
      const gnUsedFor = container.querySelector('[data-testid="grade-used-for-game_nuggets"]');
      expect(gnUsedFor).not.toBeNull();
      expect(gnUsedFor!.textContent).toContain(CALL379_USED_FOR_COPY.game_nuggets);
    } finally {
      await act(async () => {
        root.unmount();
      });
      container.remove();
    }
  });
});
