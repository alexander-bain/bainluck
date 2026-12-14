import { readFileSync } from "fs";
import { join } from "path";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import SearchEvalWorkspace from "@/components/admin/SearchEvalWorkspace";
import type { SearchEvalItem, SearchEvalScoresResponse } from "@/lib/searchEval";

const REPO_ROOT = join(__dirname, "../../..");

const SAMPLE_ITEM: SearchEvalItem = {
  item_key: "7",
  draw_index: 7,
  group: "top_20",
  count_band: "25+",
  query: "meadowlark championship",
  cards: [
    {
      card_id: "market:901",
      kind: "market",
      id: 901,
      title: "Meadowlark Cup Winner",
      subtitle: "Annual finals",
      category: "Sports",
      outcomes: ["Meadowlark Owls", "Redwood Stags"],
    },
    {
      card_id: "event:902",
      kind: "event",
      id: 902,
      title: "Redwood Stags @ Meadowlark Owls",
      subtitle: "League Cup",
      category: "basketball",
      outcomes: ["Meadowlark Owls", "Redwood Stags"],
    },
  ],
};

function renderWorkspace(
  overrides: Partial<React.ComponentProps<typeof SearchEvalWorkspace>> = {}
): string {
  return renderToStaticMarkup(
    <SearchEvalWorkspace
      tab="grade"
      onTabChange={jest.fn()}
      loading={false}
      ownerForbidden={false}
      loadError={null}
      onRetryLoad={jest.fn()}
      total={200}
      gradedCount={6}
      currentItem={SAMPLE_ITEM}
      submitting={false}
      submitError={null}
      onSubmitAnswer={jest.fn()}
      scores={null}
      scoresLoading={false}
      scoresError={null}
      includeHeldBack={true}
      onToggleHeldBack={jest.fn()}
      onRefreshScores={jest.fn()}
      {...overrides}
    />
  );
}

describe("SearchEvalWorkspace & /grade/search page (#15675 Call 363)", () => {
  test("renders the query verbatim and mixed unlabelled candidate cards without leaking holdout/provenance", () => {
    const leakyItem = {
      ...SAMPLE_ITEM,
      holdout: true,
      served_first_card_id: "event:902",
      count: 412,
    } as unknown as SearchEvalItem;

    const html = renderWorkspace({ currentItem: leakyItem });

    expect(html).toContain("6 of 200 graded");
    expect(html).toContain("meadowlark championship");
    expect(html).toContain("Meadowlark Cup Winner");
    expect(html).toContain("Redwood Stags @ Meadowlark Owls");
    expect(html).toContain("Nothing here fits");
    expect(html).toContain("Can&#x27;t tell what they wanted");

    expect(html).not.toContain("holdout");
    expect(html).not.toContain("served_first_card_id");
    expect(html).not.toContain("wide lookup");
    expect(html).not.toContain("412");
  });

  test("renders empty-cards notice and keeps both bottom options available", () => {
    const html = renderWorkspace({
      currentItem: { ...SAMPLE_ITEM, cards: [] },
    });

    expect(html).toContain("No candidate cards matched offline.");
    expect(html).toContain("Nothing here fits");
    expect(html).toContain("Can&#x27;t tell what they wanted");
  });

  test("renders owner-only access message on 401/403", () => {
    const html = renderWorkspace({ ownerForbidden: true });

    expect(html).toContain("Owner access required");
    expect(html).not.toContain("meadowlark championship");
  });

  test("renders completed state and weighted totals view", () => {
    const doneHtml = renderWorkspace({ currentItem: null });
    expect(doneHtml).toContain("All caught up");
    expect(doneHtml).toContain("View totals");

    const scores: SearchEvalScoresResponse = {
      slate_id: "search-first-200-v1",
      include_held_back: true,
      weighted_headline: {
        right_first: 300,
        wrong_first: 50,
        nothing_shown: 30,
        unclear: 20,
        total_weight: 400,
      },
      per_group: {
        top_20: { graded: 20, right_first: 16, wrong_first: 2, nothing_shown: 1, unclear: 1 },
      },
    };
    const totalsHtml = renderWorkspace({ tab: "totals", scores });
    expect(totalsHtml).toContain("Weighted headline");
    expect(totalsHtml).toContain("75%");
    expect(totalsHtml).toContain("Top 20 searches");
  });

  test("page locks to owner-only, pauses Discover learning, targets Call 363 routes, and marks noindex", () => {
    const pageSrc = readFileSync(
      join(REPO_ROOT, "frontend/app/grade/search/page.tsx"),
      "utf8"
    );
    const layoutSrc = readFileSync(
      join(REPO_ROOT, "frontend/app/grade/search/layout.tsx"),
      "utf8"
    );

    expect(pageSrc).toContain('minLevel="owner"');
    expect(pageSrc).toContain("allowSecretFallback={false}");
    expect(pageSrc).toContain("setDiscoverLearningGate(() => false)");
    expect(pageSrc).toContain("usePageTracking");
    expect(pageSrc).toContain("useScrollDepth");
    expect(pageSrc).toContain("useEngagementTime");
    expect(pageSrc).toContain("/api/admin/ranking/search-eval");
    expect(pageSrc).toContain("/api/admin/ranking/search-eval/grade");
    expect(pageSrc).toContain("/api/admin/ranking/search-eval/scores");
    expect(pageSrc).not.toContain("served_first_card_id");
    expect(layoutSrc).toContain("robots: { index: false, follow: false }");
  });
});
