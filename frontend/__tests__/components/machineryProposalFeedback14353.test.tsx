import { minimalDom } from "../helpers/minimalDom";
import fs from "fs";
import path from "path";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { renderToStaticMarkup } from "react-dom/server";
import { RoundupCard } from "@/components/discover/roundup/RoundupCard";
import { MachineryProposalFeedbackBar } from "@/components/discover/MachineryProposalControls";
import {
  describeProposalChangesSinceVerdict,
  extractKitPreviewProposals,
  extractProposedGroupingsFromFeed,
  isProposedMachineryGrouping,
  shouldReaskKeptProposal,
  sortProposalsNewestFirst,
} from "@/lib/machineryProposals";
import type { FeedItem, FeedRoundupContract, FeedThemeCollectionRef } from "@/lib/types";

type DomNode = {
  tagName?: string;
  textContent: string;
  childNodes: DomNode[];
  [extra: string]: unknown;
};

function walk(node: DomNode): DomNode[] {
  return [node, ...node.childNodes.flatMap((child) => walk(child))];
}

function getReactProps(node: DomNode): Record<string, unknown> {
  const key = Object.keys(node).find((k) => k.startsWith("__reactProps$"));
  return key ? (node[key] as Record<string, unknown>) : {};
}

function makeProposalContract(): FeedRoundupContract {
  return {
    kicker: "TECH · AI RACE",
    footer: "",
    tag: null,
    rows: [
      {
        market_id: 701,
        outcome_id: 1,
        label: "Model A leads benchmarks",
        probability: 0.62,
        rendered_percent: 62,
      },
      {
        market_id: 702,
        outcome_id: 2,
        label: "Model B shipped first",
        probability: 0.38,
        rendered_percent: 38,
      },
    ],
    machinery_card: {
      slug: "machinery-ai-model-leaderboard-2026",
      form_id: "contender_spotlight",
      kicker: "TECH · AI RACE",
      title: "AI Model Leaderboard 2026",
      subtitle: "4 markets across 2 sections",
      footer: "Open the full set",
      destination_href: "/collections/machinery-ai-model-leaderboard-2026",
      section_count: 2,
      rows: [
        { outcome_id: 1, name: "Model A leads benchmarks", probability: 0.62, rendered_percent: 62 },
        { outcome_id: 2, name: "Model B shipped first", probability: 0.38, rendered_percent: 38 },
      ],
    },
  };
}

function makeFeedMembers(): FeedItem[] {
  return [
    {
      type: "futures",
      score: 80,
      reason: "",
      headline: null,
      data: { id: 701, name: "Model A leads benchmarks?", source: "kalshi", top_outcomes: [] } as never,
    },
    {
      type: "futures",
      score: 75,
      reason: "",
      headline: null,
      data: { id: 702, name: "Model B shipped first?", source: "polymarket", top_outcomes: [] } as never,
    },
  ];
}

describe("#14353 Proposed machinery grouping controls", () => {
  const prevMachineryFlag = process.env.NEXT_PUBLIC_CONTAINER_MACHINERY_SLICE1;

  beforeEach(() => {
    process.env.NEXT_PUBLIC_CONTAINER_MACHINERY_SLICE1 = "true";
  });

  afterEach(() => {
    process.env.NEXT_PUBLIC_CONTAINER_MACHINERY_SLICE1 = prevMachineryFlag;
  });

  it("identifies proposed machinery groupings only when bundle id starts with roundup:machinery- and carries machinery_card", () => {
    const contract = makeProposalContract();
    expect(isProposedMachineryGrouping("roundup:machinery-ai-model-leaderboard-2026", contract)).toBe(true);
    expect(isProposedMachineryGrouping("roundup:closest-games-tonight", contract)).toBe(false);
    expect(isProposedMachineryGrouping("roundup:machinery-ai-model-leaderboard-2026", { kicker: "X", footer: "", tag: null, rows: [] })).toBe(false);
  });

  it("hides Proposed badge and Keep/Kill bar for normal readers and shows them when showProposalControls=true", () => {
    const contract = makeProposalContract();
    const members = makeFeedMembers();
    const collectionRef: FeedThemeCollectionRef = {
      slug: "machinery-ai-model-leaderboard-2026",
      name: "AI Model Leaderboard 2026",
      href: "/collections/machinery-ai-model-leaderboard-2026",
      revision: 1,
      collection_count: 1,
    };

    const publicHtml = renderToStaticMarkup(
      <RoundupCard
        title="AI Model Leaderboard 2026"
        contract={contract}
        collectionRef={collectionRef}
        items={members}
        bundleId="roundup:machinery-ai-model-leaderboard-2026"
      />
    );
    expect(publicHtml).not.toContain('data-testid="machinery-proposed-badge"');
    expect(publicHtml).not.toContain('data-testid="proposal-keep-btn"');

    const ownerHtml = renderToStaticMarkup(
      <RoundupCard
        title="AI Model Leaderboard 2026"
        contract={contract}
        collectionRef={collectionRef}
        items={members}
        bundleId="roundup:machinery-ai-model-leaderboard-2026"
        showProposalControls
      />
    );
    expect(ownerHtml).toContain('data-testid="machinery-proposed-badge"');
    expect(ownerHtml).toContain("Proposed");
    expect(ownerHtml).toContain('data-testid="proposal-keep-btn"');
    expect(ownerHtml).toContain('data-testid="proposal-kill-btn"');
    expect(ownerHtml).toContain('data-testid="proposal-why-input"');
  });

  it("submits Keep/Kill with optional why and day's members", async () => {
    const host = (
      minimalDom.document as unknown as {
        createElement: (tag: string) => DomNode;
      }
    ).createElement("div");
    const root: Root = createRoot(host as unknown as Element);
    const onSubmit = jest.fn().mockResolvedValue(undefined);

    await act(async () => {
      root.render(
        <MachineryProposalFeedbackBar
          groupingId="roundup:machinery-ai-model-leaderboard-2026"
          title="AI Model Leaderboard 2026"
          memberIds={[701, 702]}
          memberNames={["Model A leads benchmarks?", "Model B shipped first?"]}
          onSubmit={onSubmit}
        />
      );
    });

    const inputNode = walk(host).find((n) => n.tagName === "INPUT");
    if (!inputNode) throw new Error("Expected proposal why input");
    const inputProps = getReactProps(inputNode) as {
      onChange?: (e: { target: { value: string } }) => void;
    };
    await act(async () => {
      inputProps.onChange?.({ target: { value: "2 of 4 unrelated" } });
    });

    const killBtn = walk(host).find(
      (n) => n.tagName === "BUTTON" && n.textContent.trim() === "Kill"
    );
    if (!killBtn) throw new Error("Expected Kill button");
    const killProps = getReactProps(killBtn) as { onClick?: () => void };
    await act(async () => {
      killProps.onClick?.();
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(onSubmit).toHaveBeenCalledWith({
      grouping_id: "roundup:machinery-ai-model-leaderboard-2026",
      label: "kill",
      why: "2 of 4 unrelated",
      title: "AI Model Leaderboard 2026",
      member_ids: [701, 702],
      member_names: ["Model A leads benchmarks?", "Model B shipped first?"],
    });

    await act(async () => {
      root.unmount();
    });
  });

  it("extracts only roundup:machinery-* bundles with machinery_card from feed items", () => {
    const feedItems: FeedItem[] = [
      {
        type: "bundle",
        score: 90,
        reason: "",
        headline: null,
        data: {
          id: "roundup:machinery-ai-model-leaderboard-2026",
          kind: "roundup",
          title: "AI Model Leaderboard 2026",
          items: makeFeedMembers(),
          roundup: makeProposalContract(),
        } as never,
      },
      {
        type: "bundle",
        score: 85,
        reason: "",
        headline: null,
        data: {
          id: "roundup:closest-games-tonight",
          kind: "roundup",
          title: "Closest Games",
          items: makeFeedMembers(),
          roundup: { kicker: "SPORTS", footer: "", tag: null, rows: [] },
        } as never,
      },
    ];
    const extracted = extractProposedGroupingsFromFeed(feedItems);
    expect(extracted).toHaveLength(1);
    expect(extracted[0].grouping_id).toBe("roundup:machinery-ai-model-leaderboard-2026");
    expect(extracted[0].member_ids).toEqual([701, 702]);
  });

  it("remembers an unchanged grouping across days (even with reordered members) and explains title or member changes", () => {
    const unchanged = describeProposalChangesSinceVerdict(
      {
        title: "AI Model Leaderboard 2026",
        member_ids: [702, 701],
        member_names: ["Model B shipped first?", "Model A leads benchmarks?"],
      },
      {
        grouping_id: "roundup:machinery-ai-model-leaderboard-2026",
        label: "keep",
        review_day: "2025-11-10",
        title: "AI Model Leaderboard 2026",
        member_ids: [701, 702],
        member_names: ["Model A leads benchmarks?", "Model B shipped first?"],
      }
    );
    expect(unchanged.changed).toBe(false);
    expect(unchanged.summaryText).toBeNull();

    const modified = describeProposalChangesSinceVerdict(
      {
        title: "AI Frontier Race 2026",
        member_ids: [701, 703],
        member_names: ["Model A leads benchmarks?", "Model C ships open weights?"],
      },
      {
        grouping_id: "roundup:machinery-ai-model-leaderboard-2026",
        label: "keep",
        review_day: "2025-11-10",
        title: "AI Model Leaderboard 2026",
        member_ids: [701, 702],
        member_names: ["Model A leads benchmarks?", "Model B shipped first?"],
      }
    );
    expect(modified.changed).toBe(true);
    expect(modified.titleChanged).toBe(true);
    expect(modified.addedMembers).toEqual(["Model C ships open weights?"]);
    expect(modified.removedMembers).toEqual(["Model B shipped first?"]);
    expect(modified.summaryText).toContain('Title changed from "AI Model Leaderboard 2026" to "AI Frontier Race 2026"');
    expect(modified.summaryText).toContain("Added: Model C ships open weights?");
    expect(modified.summaryText).toContain("Removed: Model B shipped first?");
  });

  it("opens /admin/groupings-preview on unanswered newest-first and re-asks a Kept grouping only when >50% of its members are new", () => {
    const pageSrc = fs.readFileSync(
      path.join(__dirname, "..", "..", "app", "admin", "groupings-preview", "page.tsx"),
      "utf-8"
    );
    expect(pageSrc).toContain('useState<"all" | "unanswered">("unanswered")');

    // Unanswered -> ask
    expect(
      shouldReaskKeptProposal(
        { title: "New Grouping", member_ids: [1, 2, 3], member_names: ["A", "B", "C"] },
        null
      )
    ).toBe(true);

    // Kept with 1 of 4 new (25% <= 50%) -> do NOT re-ask
    expect(
      shouldReaskKeptProposal(
        { title: "Tech Race", member_ids: [1, 2, 3, 99], member_names: ["A", "B", "C", "D"] },
        {
          grouping_id: "roundup:machinery-tech",
          label: "keep",
          title: "Tech Race",
          member_ids: [1, 2, 3, 4],
          member_names: ["A", "B", "C", "Old"],
        }
      )
    ).toBe(false);

    // Kept with 2 of 4 new (50% not >50%) -> do NOT re-ask
    expect(
      shouldReaskKeptProposal(
        { title: "Tech Race", member_ids: [1, 2, 98, 99], member_names: ["A", "B", "X", "Y"] },
        {
          grouping_id: "roundup:machinery-tech",
          label: "keep",
          title: "Tech Race",
          member_ids: [1, 2, 3, 4],
          member_names: ["A", "B", "C", "D"],
        }
      )
    ).toBe(false);

    // Kept with 3 of 4 new (75% > 50%) -> re-ask
    expect(
      shouldReaskKeptProposal(
        { title: "Tech Race", member_ids: [1, 97, 98, 99], member_names: ["A", "W", "X", "Y"] },
        {
          grouping_id: "roundup:machinery-tech",
          label: "keep",
          title: "Tech Race",
          member_ids: [1, 2, 3, 4],
          member_names: ["A", "B", "C", "D"],
        }
      )
    ).toBe(true);

    // Newest-first sort places unanswered before previously answered, newest timestamp first
    const sorted = sortProposalsNewestFirst(
      [{ grouping_id: "roundup:machinery-old" }, { grouping_id: "roundup:machinery-mid" }, { grouping_id: "roundup:machinery-new" }],
      {
        "roundup:machinery-old": { grouping_id: "roundup:machinery-old", label: "keep", created_at: "2024-06-03T10:00:00Z" },
        "roundup:machinery-mid": { grouping_id: "roundup:machinery-mid", label: "keep", created_at: "2024-06-08T10:00:00Z" },
      }
    );
    expect(sorted.map((s) => s.grouping_id)).toEqual([
      "roundup:machinery-new",
      "roundup:machinery-mid",
      "roundup:machinery-old",
    ]);
  });

  it("extracts preview-only Kit container proposals and wires /api/containers/preview/kit-pages on /admin/groupings-preview", () => {
    const pageSrc = fs.readFileSync(
      path.join(__dirname, "..", "..", "app", "admin", "groupings-preview", "page.tsx"),
      "utf-8"
    );
    expect(pageSrc).toContain("/api/containers/preview/kit-pages");
    expect(pageSrc).toContain("extractKitPreviewProposals");

    const extracted = extractKitPreviewProposals([
      {
        slug: "synthetic-harbor-races",
        title: "Synthetic Harbor Races",
        kicker: "SPORTS",
        caption: "2 disjoint views across 4 open markets",
        covered_market_ids: [101, 102, 103, 104],
        sections: [
          { id: "s1", variant: "ranked_list", common_headline: "Top Harbor Contenders" },
          { id: "s2", variant: "dated_tiles", common_headline: "Upcoming Regatta Dates" },
        ],
      },
    ]);
    expect(extracted).toHaveLength(1);
    expect(extracted[0].grouping_id).toBe("roundup:machinery-synthetic-harbor-races");
    expect(extracted[0].member_ids).toEqual([101, 102, 103, 104]);
    expect(extracted[0].member_names).toEqual(["Top Harbor Contenders", "Upcoming Regatta Dates"]);
    expect(extracted[0].kit_preview?.kicker).toBe("SPORTS");
  });

  it("keeps /admin/groupings-preview header counts honest and renders all day chips without 5-day truncation", () => {
    const pageSrc = fs.readFileSync(
      path.join(__dirname, "..", "..", "app", "admin", "groupings-preview", "page.tsx"),
      "utf-8"
    );
    expect(pageSrc).not.toContain("proposed today");
    expect(pageSrc).not.toContain("summary.by_day.slice(");
    expect(pageSrc).toContain("in feed");
    expect(pageSrc).toContain("answered (any day)");
    expect(pageSrc).toContain("All-time distinct:");
    expect(pageSrc).toContain("summary.by_day.map");
  });

  it("shows a warning on failed /api/containers/preview/kit-pages, preserves prior previews, and suppresses completion message", () => {
    const pageSrc = fs.readFileSync(
      path.join(__dirname, "..", "..", "app", "admin", "groupings-preview", "page.tsx"),
      "utf-8"
    );
    expect(pageSrc).toContain("kitPreviewError");
    expect(pageSrc).toContain('kitRes.status === "error"');
    expect(pageSrc).toContain("loadingProposals");
    expect(pageSrc).toContain("prev.filter((p) => Boolean(p.kit_preview))");
    expect(pageSrc).toContain("proposalsError || kitPreviewError");
    expect(pageSrc).not.toContain('.catch(() => ({ pages: [] }))');
    expect(pageSrc).not.toContain("(${kitFetchError})");
  });
});
