/** @jest-environment jsdom */
import { readFileSync } from "fs";
import { join } from "path";
import { TextEncoder as NodeTextEncoder } from "util";
import React, { act } from "react";
import { createRoot } from "react-dom/client";

if (typeof globalThis.TextEncoder === "undefined") {
  (globalThis as unknown as { TextEncoder: typeof NodeTextEncoder }).TextEncoder = NodeTextEncoder;
}
// eslint-disable-next-line @typescript-eslint/no-require-imports
const { renderToStaticMarkup } = require("react-dom/server") as typeof import("react-dom/server");
import SearchEvalWorkspace from "@/components/admin/SearchEvalWorkspace";
import {
  EMPTY_SEARCH_RIGHT_NOTHING_LABEL,
  EMPTY_SEARCH_SOMETHING_FIT_ANSWER,
  EMPTY_SEARCH_SOMETHING_FIT_LABEL,
  EMPTY_SEARCH_SOMETHING_FIT_NOTE_PROMPT,
  NO_CARDS_FOUND_COPY,
  REFUSED_CARDS_COPY,
  buildGradePayload,
  filterPlayableSearchEvalCards,
  isBlankOrPlaceholderSearchText,
  sanitizeSearchEvalItems,
  type SearchEvalItem,
  type SearchEvalScoresResponse,
} from "@/lib/searchEval";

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
      category: "basketball_nba",
      status: "open",
      outcomes: ["Meadowlark Owls", "Redwood Stags"],
    },
    {
      card_id: "event:902",
      kind: "event",
      id: 902,
      title: "Redwood Stags @ Meadowlark Owls",
      subtitle: "basketball_nba",
      category: "basketball_nba",
      commence_time: "2025-12-14T23:30:00Z",
      status: "scheduled",
      outcomes: ["Meadowlark Owls", "Redwood Stags"],
    },
    {
      card_id: "team:903",
      kind: "team",
      id: 903,
      title: "Meadowlark Owls",
      category: "basketball_nba",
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
      passDay="2025-12-13"
      currentItem={SAMPLE_ITEM}
      canGoBack
      onBackOne={jest.fn()}
      submitting={false}
      submitError={null}
      onSubmitAnswer={jest.fn()}
      scores={null}
      scoresLoading={false}
      scoresError={null}
      includeHeldBack={false}
      onToggleHeldBack={jest.fn()}
      onRefreshScores={jest.fn()}
      {...overrides}
    />
  );
}

describe("SearchEvalWorkspace & /grade/search page (#15675 Calls 363 & 368)", () => {
  beforeAll(() => {
    jest.useFakeTimers();
    jest.setSystemTime(new Date("2025-12-14T20:00:00Z"));
  });

  afterAll(() => {
    jest.useRealTimers();
  });

  test("renders kind labels, pass day, Back one, pinned answers, and drops raw sport keys and title-repeating chips", () => {
    const leakyItem = {
      ...SAMPLE_ITEM,
      holdout: true,
      served_first_card_id: "event:902",
      count: 412,
    } as unknown as SearchEvalItem;

    const html = renderWorkspace({ currentItem: leakyItem });

    expect(html).toContain("6 of 200 answered");
    expect(html).toContain("Back one");
    expect(html).toContain("meadowlark championship");
    expect(html).toContain("Results as of Dec 13");
    expect(html).toContain("Market");
    expect(html).toContain("Game");
    expect(html).toContain("Team");
    expect(html).toContain("NBA");
    expect(html).toContain("Scheduled");
    expect(html).toContain("Nothing here fits");
    expect(html).toContain("Can&#x27;t tell what they wanted");
    expect(html).toContain('data-testid="search-eval-pinned-answers"');

    // No raw sport keys, no holdout/provenance leaks, and event card drops duplicate side chips.
    expect(html).not.toContain("basketball_nba");
    expect(html).not.toContain("holdout");
    expect(html).not.toContain("served_first_card_id");
    expect(html).not.toContain("412");
  });

  test("Call 388: empty search shows the three empty-search answers instead of Nothing here fits", () => {
    const html = renderWorkspace({
      currentItem: { ...SAMPLE_ITEM, cards: [] },
    });

    expect(html).toContain("No cards were found for this search.");
    expect(html).not.toContain("offline");
    expect(html).toContain(EMPTY_SEARCH_RIGHT_NOTHING_LABEL);
    expect(html).toContain(EMPTY_SEARCH_SOMETHING_FIT_LABEL);
    expect(html).toContain("Can&#x27;t tell what they wanted");
    expect(html).not.toContain("Nothing here fits");
  });

  test("locks totals until all 200 searches are answered", () => {
    const html = renderWorkspace({
      tab: "totals",
      gradedCount: 6,
      total: 200,
      scores: {
        slate_id: "search-first-200-v1",
        weighted_headline: { right_first: 100, total_weight: 100 },
        per_group: {},
      },
    });

    expect(html).toContain("6 of 200 answered");
    expect(html).toContain("Score totals stay closed until all 200 searches are answered.");
    expect(html).not.toContain("Weighted headline");
    expect(html).not.toContain("Right first");
  });

  test("renders owner-only access message on 401/403", () => {
    const html = renderWorkspace({ ownerForbidden: true });

    expect(html).toContain("Owner access required");
    expect(html).not.toContain("meadowlark championship");
  });

  test("renders completed state and Call 368 weighted totals view once all 200 are answered", () => {
    const doneHtml = renderWorkspace({ currentItem: null, gradedCount: 200, total: 200 });
    expect(doneHtml).toContain("All caught up");
    expect(doneHtml).toContain("View totals");
    expect(doneHtml).toContain("Back one");

    const scores: SearchEvalScoresResponse = {
      slate_id: "search-first-200-v1",
      include_held_back: false,
      weighted_headline: {
        right_first: 250,
        wrong_first: 50,
        nothing_shown_something_fit: 40,
        nothing_shown_nothing_fit: 30,
        unclear: 20,
        not_judged: 10,
        total_weight: 400,
      },
      per_group: {
        top_20: {
          graded: 20,
          right_first: 14,
          wrong_first: 2,
          nothing_shown_something_fit: 1,
          nothing_shown_nothing_fit: 1,
          unclear: 1,
          not_judged: 1,
        },
      },
    };
    const totalsHtml = renderWorkspace({
      tab: "totals",
      gradedCount: 200,
      total: 200,
      scores,
      includeHeldBack: false,
    });
    expect(totalsHtml).toContain("Weighted headline");
    expect(totalsHtml).toContain("63%");
    expect(totalsHtml).toContain("Nothing shown, something fit");
    expect(totalsHtml).toContain("Nothing shown, nothing fit");
    expect(totalsHtml).toContain("Not judged");
    expect(totalsHtml).toContain("Top 20 searches");
  });

  test("page locks to owner-only, keeps includeHeldBack false by default, locks totals until allComplete, and marks noindex", () => {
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
    expect(pageSrc).toContain("useState(false)");
    expect(pageSrc).toContain("if (!secret || !allComplete) return;");
    expect(pageSrc).toContain("usePageTracking");
    expect(pageSrc).toContain("useScrollDepth");
    expect(pageSrc).toContain("useEngagementTime");
    expect(pageSrc).toContain("/api/admin/ranking/search-eval");
    expect(pageSrc).toContain("/api/admin/ranking/search-eval/grade");
    expect(pageSrc).toContain("/api/admin/ranking/search-eval/scores");
    expect(pageSrc).not.toContain("served_first_card_id");
    expect(pageSrc).toContain("sanitizeSearchEvalItems");
    expect(pageSrc).toContain("filterPlayableSearchEvalCards");
    expect(layoutSrc).toContain("robots: { index: false, follow: false }");
  });

  test("Call 379: /grade/search uses the shared no-words rule for card titles and refuses placeholder cards without masking them as empty search results", () => {
    expect(isBlankOrPlaceholderSearchText("")).toBe(true);
    expect(isBlankOrPlaceholderSearchText("   ")).toBe(true);
    expect(isBlankOrPlaceholderSearchText("<empty>")).toBe(true);
    expect(isBlankOrPlaceholderSearchText("<skipped>")).toBe(true);
    expect(isBlankOrPlaceholderSearchText("<placeholder>")).toBe(true);
    expect(isBlankOrPlaceholderSearchText("T.B.D.")).toBe(true);
    expect(isBlankOrPlaceholderSearchText("[placeholder]")).toBe(true);
    expect(isBlankOrPlaceholderSearchText("\uff34\uff22\uff24")).toBe(true);
    expect(isBlankOrPlaceholderSearchText("TODO: tbd")).toBe(true);
    expect(isBlankOrPlaceholderSearchText("<b>Owls</b> win")).toBe(false);
    expect(isBlankOrPlaceholderSearchText("Will <team> reach the finals?")).toBe(false);
    expect(isBlankOrPlaceholderSearchText("Teams < 50%")).toBe(false);
    expect(isBlankOrPlaceholderSearchText("Meadowlark Owls")).toBe(false);

    const dirtyItem: SearchEvalItem = {
      ...SAMPLE_ITEM,
      cards: [
        { card_id: "bad-1", kind: "market", id: 1, title: "<empty>" },
        { card_id: "bad-2", kind: "market", id: 2, title: "   " },
        { card_id: "bad-3", kind: "event", id: 3, title: "T.B.D." },
        SAMPLE_ITEM.cards[0],
      ],
    };
    const playable = filterPlayableSearchEvalCards(dirtyItem.cards);
    expect(playable.map((c) => c.card_id)).toEqual(["market:901"]);

    const html = renderWorkspace({ currentItem: dirtyItem });
    expect(html).not.toContain("&lt;empty&gt;");
    expect(html).not.toContain("T.B.D.");
    expect(html).toContain("Meadowlark Cup Winner");
    expect(html).not.toContain('data-testid="search-eval-card-1"');

    // When cards were returned by search but every card was refused, show a distinct refusal state
    // and hide pick/nothing-fits/unclear controls so producer bugs never write empty-search grades.
    const allBadItem: SearchEvalItem = {
      ...SAMPLE_ITEM,
      cards: [
        { card_id: "bad-1", kind: "market", id: 1, title: "<empty>" },
        { card_id: "bad-2", kind: "market", id: 2, title: "<skipped>" },
      ],
    };
    const allBadHtml = renderWorkspace({
      currentItem: allBadItem,
      onSkipRefusedItem: jest.fn(),
      refusedQueryNotice: "1 search was withheld because the query had no usable words.",
    });
    expect(allBadHtml).toContain(REFUSED_CARDS_COPY);
    expect(allBadHtml).not.toContain(NO_CARDS_FOUND_COPY);
    expect(allBadHtml).not.toContain('data-testid="search-eval-card-0"');
    expect(allBadHtml).not.toContain("Nothing here fits");
    expect(allBadHtml).not.toContain("Can&#x27;t tell what they wanted");
    expect(allBadHtml).toContain('data-testid="search-eval-skip-refused"');
    expect(allBadHtml).toContain("1 search was withheld because the query had no usable words.");

    // Truly empty search (zero cards returned) renders NO_CARDS_FOUND_COPY and Call 388's three empty answers.
    const trueEmptyHtml = renderWorkspace({
      currentItem: { ...SAMPLE_ITEM, cards: [] },
    });
    expect(trueEmptyHtml).toContain(NO_CARDS_FOUND_COPY);
    expect(trueEmptyHtml).toContain(EMPTY_SEARCH_RIGHT_NOTHING_LABEL);
    expect(trueEmptyHtml).toContain(EMPTY_SEARCH_SOMETHING_FIT_LABEL);

    const sanitized = sanitizeSearchEvalItems([
      { ...SAMPLE_ITEM, item_key: "bad-q", query: "<skipped>" },
      dirtyItem,
      allBadItem,
    ]);
    expect(sanitized.refusedQueryCount).toBe(1);
    expect(sanitized.items.map((i) => i.item_key)).toEqual(["7", "7"]);
    expect(sanitized.items[0].cards.map((c) => c.card_id)).toEqual(["market:901"]);
    expect(sanitized.items[0].refusedCardCount).toBe(3);
    expect(sanitized.items[1].cards).toEqual([]);
    expect(sanitized.items[1].refusedCardCount).toBe(2);

    // Passing sanitized all-bad item (cards: [], refusedCardCount: 2) still shows withheld state end-to-end.
    const sanitizedAllBadHtml = renderWorkspace({
      currentItem: sanitized.items[1],
      onSkipRefusedItem: jest.fn(),
    });
    expect(sanitizedAllBadHtml).toContain(REFUSED_CARDS_COPY);
    expect(sanitizedAllBadHtml).not.toContain(NO_CARDS_FOUND_COPY);
    expect(sanitizedAllBadHtml).not.toContain("Nothing here fits");

    // Skipping the last item when searches/cards were withheld never renders "All caught up".
    const withheldDoneHtml = renderWorkspace({
      currentItem: null,
      gradedCount: 18,
      total: 18,
      withheldCount: 2,
      canGoBack: true,
    });
    expect(withheldDoneHtml).toContain("Graded searches complete (2 withheld)");
    expect(withheldDoneHtml).not.toContain("All caught up");
    expect(withheldDoneHtml).not.toContain("Every search in this 200-search set has an answer saved.");
    expect(withheldDoneHtml).toContain("View totals");

    const pageSrc = readFileSync(
      join(REPO_ROOT, "frontend/app/grade/search/page.tsx"),
      "utf8"
    );
    expect(pageSrc).toContain("currentItem.refusedCardCount");
    expect(pageSrc).toContain("sanitized.refusedQueryCount");
  });

  test("Call 372 follow-up: refuses punctuation/zero-width card titles, keeps punctuation-only queries, and notes partly withheld cards", () => {
    // Card titles require at least one Unicode letter or digit outside <...> tokens.
    expect(isBlankOrPlaceholderSearchText("\u200B")).toBe(true);
    expect(isBlankOrPlaceholderSearchText("\u200B\uFEFF \u00AD")).toBe(true);
    expect(isBlankOrPlaceholderSearchText("\u3164")).toBe(true);
    expect(isBlankOrPlaceholderSearchText("...")).toBe(true);
    expect(isBlankOrPlaceholderSearchText("—")).toBe(true);
    expect(isBlankOrPlaceholderSearchText("???")).toBe(true);
    expect(isBlankOrPlaceholderSearchText("Åland Cup 2026")).toBe(false);

    // Search queries keep visible punctuation typed by a person, while refusing zero-width/invisible-only strings.
    const { isBlankOrUnusableSearchQuery, formatPartialWithheldCardsCopy } =
      require("@/lib/searchEval") as typeof import("@/lib/searchEval");
    expect(isBlankOrUnusableSearchQuery("\u200B")).toBe(true);
    expect(isBlankOrUnusableSearchQuery("\u200B\uFEFF \u00AD")).toBe(true);
    expect(isBlankOrUnusableSearchQuery("   ")).toBe(true);
    expect(isBlankOrUnusableSearchQuery("<empty>")).toBe(true);
    expect(isBlankOrUnusableSearchQuery("...")).toBe(false);
    expect(isBlankOrUnusableSearchQuery("—")).toBe(false);
    expect(isBlankOrUnusableSearchQuery("???")).toBe(false);
    expect(isBlankOrUnusableSearchQuery("Teams < 50%")).toBe(false);

    expect(formatPartialWithheldCardsCopy(0)).toBeNull();
    expect(formatPartialWithheldCardsCopy(1)).toBe(
      "1 returned card had no title and is not shown."
    );
    expect(formatPartialWithheldCardsCopy(2)).toBe(
      "2 returned cards had no titles and are not shown."
    );

    const sanitized = sanitizeSearchEvalItems([
      { ...SAMPLE_ITEM, item_key: "zwsp-q", query: "\u200B\uFEFF" },
      {
        ...SAMPLE_ITEM,
        item_key: "punct-q-mixed-cards",
        query: "???",
        cards: [
          { card_id: "bad-punct", kind: "market", id: 1, title: "..." },
          { card_id: "bad-dash", kind: "market", id: 2, title: "—" },
          { card_id: "bad-zwsp", kind: "market", id: 3, title: "\u200B" },
          SAMPLE_ITEM.cards[0],
        ],
      },
      {
        ...SAMPLE_ITEM,
        item_key: "single-withheld-card",
        query: "meadowlark",
        cards: [
          SAMPLE_ITEM.cards[0],
          { card_id: "bad-one", kind: "market", id: 4, title: "\u200B" },
        ],
      },
    ]);
    expect(sanitized.refusedQueryCount).toBe(1);
    expect(sanitized.items.map((i) => i.item_key)).toEqual([
      "punct-q-mixed-cards",
      "single-withheld-card",
    ]);
    expect(sanitized.items[0].cards.map((c) => c.card_id)).toEqual(["market:901"]);
    expect(sanitized.items[0].refusedCardCount).toBe(3);
    expect(sanitized.items[1].refusedCardCount).toBe(1);

    const oneWithheldHtml = renderWorkspace({ currentItem: sanitized.items[1] });
    expect(oneWithheldHtml).toContain("Meadowlark Cup Winner");
    expect(oneWithheldHtml).toContain("1 returned card had no title and is not shown.");

    const threeWithheldHtml = renderWorkspace({ currentItem: sanitized.items[0] });
    expect(threeWithheldHtml).toContain("3 returned cards had no titles and are not shown.");

    // Raw dirty item without pre-sanitization also shows the partial withheld note.
    const rawPartialHtml = renderWorkspace({
      currentItem: {
        ...SAMPLE_ITEM,
        cards: [
          SAMPLE_ITEM.cards[0],
          { card_id: "bad-dash", kind: "market", id: 9, title: "—" },
        ],
      },
    });
    expect(rawPartialHtml).toContain("1 returned card had no title and is not shown.");
  });

  test("withheld finish states say totals cover gradable searches at 198 and never claim all 200 or 0 graded totals", () => {
    const partialHtml = renderWorkspace({
      currentItem: null,
      gradedCount: 198,
      total: 198,
      withheldCount: 2,
      canGoBack: true,
    });
    expect(partialHtml).toContain("Graded searches complete (2 withheld)");
    expect(partialHtml).toContain("Totals cover only the 198 graded searches.");
    expect(partialHtml).toContain("from the searches that could be graded");
    expect(partialHtml).not.toContain("once all 200 are graded");
    expect(partialHtml).toContain("View totals");

    const allWithheldHtml = renderWorkspace({
      currentItem: null,
      gradedCount: 0,
      total: 0,
      withheldCount: 200,
      canGoBack: true,
    });
    expect(allWithheldHtml).toContain("Graded searches complete (200 withheld)");
    expect(allWithheldHtml).toContain("so there are no graded searches to score.");
    expect(allWithheldHtml).toContain("from the searches that could be graded");
    expect(allWithheldHtml).not.toContain("0 graded searches.");
    expect(allWithheldHtml).not.toContain("once all 200 are graded");
    expect(allWithheldHtml).not.toContain("View totals");
  });

  test("Call 388 Rule 1 & Rule 6: pins empty search with all three answers and note input, while with-cards search keeps Nothing here fits", () => {
    expect(EMPTY_SEARCH_SOMETHING_FIT_ANSWER).toBe("something_should_have_come_up");
    expect(buildGradePayload("7", "something_should_have_come_up", null, "Owls game")).toEqual({
      item_key: "7",
      answer: "something_should_have_come_up",
      chosen_card_id: null,
      note: "Owls game",
    });
    expect(buildGradePayload("7", "something_should_have_come_up", null, "x".repeat(200)).note).toHaveLength(160);
    if (typeof document === "undefined") {
      return;
    }
    (globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
    const host = document.createElement("div");
    document.body.appendChild(host);
    const root = createRoot(host);
    const submitted: Array<[string, string | null | undefined, string | null | undefined]> = [];

    const emptyItem: SearchEvalItem = {
      item_key: "901",
      group: "zero_result_single",
      query: "meadowlark spring scrimmage",
      cards: [],
    };
    act(() => {
      root.render(
        <SearchEvalWorkspace
          tab="grade"
          onTabChange={jest.fn()}
          loading={false}
          ownerForbidden={false}
          loadError={null}
          onRetryLoad={jest.fn()}
          total={200}
          gradedCount={1}
          passDay="2025-12-13"
          currentItem={emptyItem}
          canGoBack={false}
          onBackOne={jest.fn()}
          submitting={false}
          submitError={null}
          onSubmitAnswer={(ans, chosen, note) => submitted.push([ans, chosen, note])}
          scores={null}
          scoresLoading={false}
          scoresError={null}
          includeHeldBack={false}
          onToggleHeldBack={jest.fn()}
          onRefreshScores={jest.fn()}
        />,
      );
    });

    expect(host.textContent).toContain("No cards were found for this search.");
    const rightNothingBtn = host.querySelector('[data-testid="search-eval-nothing-fits"]') as HTMLButtonElement;
    const somethingFitBtn = host.querySelector('[data-testid="search-eval-something-fit"]') as HTMLButtonElement;
    const unclearBtn = host.querySelector('[data-testid="search-eval-unclear"]') as HTMLButtonElement;
    expect(rightNothingBtn.textContent).toContain(EMPTY_SEARCH_RIGHT_NOTHING_LABEL);
    expect(somethingFitBtn.textContent).toContain(EMPTY_SEARCH_SOMETHING_FIT_LABEL);
    expect(unclearBtn.textContent).toContain("Can't tell what they wanted");

    act(() => {
      rightNothingBtn.click();
    });
    expect(submitted.at(-1)).toEqual(["nothing_fits", undefined, undefined]);

    act(() => {
      unclearBtn.click();
    });
    expect(submitted.at(-1)).toEqual(["unclear", undefined, undefined]);

    act(() => {
      somethingFitBtn.click();
    });
    const notePanel = host.querySelector('[data-testid="search-eval-something-fit-panel"]');
    expect(notePanel).not.toBeNull();
    expect(EMPTY_SEARCH_SOMETHING_FIT_NOTE_PROMPT).toMatch(/optional/i);
    expect(notePanel?.textContent).toContain("What should have come up? (optional)");
    expect(notePanel?.textContent).toContain(EMPTY_SEARCH_SOMETHING_FIT_NOTE_PROMPT);
    const input = host.querySelector("#search-eval-missing-note") as HTMLInputElement;
    expect(input.placeholder).toBe(EMPTY_SEARCH_SOMETHING_FIT_NOTE_PROMPT);
    expect(input.maxLength).toBe(160);

    act(() => {
      const saveBtn = host.querySelector('[data-testid="search-eval-something-fit-save"]') as HTMLButtonElement;
      saveBtn.click();
    });
    expect(submitted.at(-1)).toEqual([EMPTY_SEARCH_SOMETHING_FIT_ANSWER, null, ""]);

    act(() => {
      root.render(
        <SearchEvalWorkspace
          tab="grade"
          onTabChange={jest.fn()}
          loading={false}
          ownerForbidden={false}
          loadError={null}
          onRetryLoad={jest.fn()}
          total={200}
          gradedCount={2}
          passDay="2025-12-13"
          currentItem={SAMPLE_ITEM}
          canGoBack={true}
          onBackOne={jest.fn()}
          submitting={false}
          submitError={null}
          onSubmitAnswer={(ans, chosen, note) => submitted.push([ans, chosen, note])}
          scores={null}
          scoresLoading={false}
          scoresError={null}
          includeHeldBack={false}
          onToggleHeldBack={jest.fn()}
          onRefreshScores={jest.fn()}
        />,
      );
    });
    expect(host.querySelector('[data-testid="search-eval-something-fit"]')).toBeNull();
    expect(host.querySelector('[data-testid="search-eval-nothing-fits"]')?.textContent).toContain("Nothing here fits");

    act(() => root.unmount());
    host.remove();
  });

  test("Call 388 / Checker #15931: 199 of 200 answered stays below 100% until all 200 are saved", () => {
    const partial = renderWorkspace({ gradedCount: 199, total: 200 });
    expect(partial).toContain("199 of 200 answered");
    expect(partial).toContain("99%");
    expect(partial).not.toContain("100%");

    const done = renderWorkspace({ gradedCount: 200, total: 200 });
    expect(done).toContain("200 of 200 answered");
    expect(done).toContain("100%");
  });
});
