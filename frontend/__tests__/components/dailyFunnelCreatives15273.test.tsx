/** @jest-environment jsdom */
// One block for each ad on the Daily funnel, the windows to choose from, and a choice of ad
// (#15273, ruling 916). Every tag and count here is made up.
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

import DailyFunnelCreativeTable, {
  biggestAdjacentDrop,
  creativeName,
  formatKept,
  type DailyFunnelCreativeRow,
  type DailyFunnelCreativeTransition,
} from "@/components/admin/DailyFunnelCreativeTable";
import DailyFunnelUtmCard, {
  DAILY_FUNNEL_MAX_DAYS,
  daysSince,
  PAID_FLOW_SINCE,
  pacificToday,
  type DailyFunnelUtmData,
} from "@/components/admin/DailyFunnelUtmCard";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const SEQUENCE = ["landing", "card_1_tap", "card_1", "card_2", "card_3", "card_4", "card_5", "five_card_result", "five_card_share"];

/** An ad's steps from the counts at each step, in order. `null` is a step no day counted. */
function ad(content: string, at: (number | null)[], more: Partial<DailyFunnelCreativeRow> = {}): DailyFunnelCreativeRow {
  const transitions: DailyFunnelCreativeTransition[] = SEQUENCE.slice(1).map((to, i) => {
    const from = at[i];
    const reached = at[i + 1];
    const available = from !== null && reached !== null;
    return {
      from_step: SEQUENCE[i],
      to_step: to,
      from_count: available ? (from as number) : 0,
      to_count: available ? (reached as number) : 0,
      retain_pct: available && (from as number) > 0 ? Math.round(((reached as number) / (from as number)) * 1000) / 10 : null,
      available,
      measured_days: available ? 1 : 0,
      excluded_days: 0,
    };
  });
  return {
    utm_source: "meta",
    utm_medium: "paid",
    utm_campaign: "winter_made_up",
    utm_content: content,
    counts: Object.fromEntries(SEQUENCE.map((step, i) => [step, at[i] ?? 0])),
    transitions,
    active_days: 2,
    first_day: "2026-12-29",
    last_day: "2026-12-30",
    days_before_paid_flow: 0,
    ...more,
  };
}

const AD_A = ad("ad_a", [200, 160, 152, 114, 108, 105, 100, 90, 9]);
const AD_B = ad("ad_b", [1200, 480, 470, 235, 220, 215, 210, 200, 10]);

const ZERO = { landing: 0, card_1: 0, card_5: 0, card_10: 0, card_15_finish: 0, board_posted: 0 };
const RATES = {
  landing_to_card_1: null,
  card_1_to_card_5: null,
  card_5_to_card_10: null,
  card_10_to_finish: null,
  finish_to_board: null,
  landing_to_finish: null,
  landing_to_board: null,
};

function data(more: Partial<DailyFunnelUtmData> = {}): DailyFunnelUtmData {
  return {
    window_days: 7,
    start_day: "2026-12-25",
    end_day: "2026-12-31",
    summary_totals: { ...ZERO, landing: 1400 },
    conversion_rates: RATES,
    rows: [],
    creatives: [AD_B, AD_A],
    paid_flow_since: "2026-12-29",
    days_before_paid_flow: 0,
    by_day: [],
    filters: { utm_sources: ["meta"], utm_campaigns: ["winter_made_up"], utm_contents: ["ad_a", "ad_b"], device_classes: ["mobile"] },
    capped_days: [],
    max_distinct_keys_per_day: 250,
    ...more,
  };
}

describe("#15273: the Daily funnel, ad by ad", () => {
  let host: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    // 11:30 PM on Dec 31 in Pacific Time, already Jan 1 in UTC: the dates below never meet the real clock.
    jest.useFakeTimers({ doNotFake: ["nextTick", "setImmediate", "clearImmediate", "setTimeout", "clearTimeout", "queueMicrotask"], now: new Date("2027-01-01T07:30:00Z") });
    host = document.body.appendChild(document.createElement("div"));
    root = createRoot(host);
  });
  afterEach(async () => {
    await act(async () => root.unmount());
    host.remove();
    jest.useRealTimers();
  });

  const find = (id: string) => host.querySelector<HTMLElement>(`[data-testid="${id}"]`);
  const all = (id: string) => [...host.querySelectorAll<HTMLElement>(`[data-testid="${id}"]`)];
  const select = (label: string) => host.querySelector<HTMLSelectElement>(`select[aria-label="${label}"]`);
  const options = (label: string) => [...(select(label)?.options ?? [])].map((o) => [o.value, o.textContent]);

  async function card(props: Partial<React.ComponentProps<typeof DailyFunnelUtmCard>> = {}): Promise<void> {
    await act(async () => {
      root.render(
        <DailyFunnelUtmCard
          data={data()}
          loading={false}
          error={undefined}
          days={7}
          onDaysChange={jest.fn()}
          utmSource=""
          onUtmSourceChange={jest.fn()}
          utmCampaign=""
          onUtmCampaignChange={jest.fn()}
          deviceClass=""
          onDeviceClassChange={jest.fn()}
          todayPt="2026-12-31"
          {...props}
        />,
      );
    });
  }
  async function choose(el: HTMLSelectElement | null, value: string): Promise<void> {
    if (!el) throw new Error("No such select");
    await act(async () => {
      el.value = value;
      el.dispatchEvent(new Event("change", { bubbles: true }));
    });
  }

  // --- one block for each ad ------------------------------------------------------------------

  it("draws one block for each ad, in the order served, with each step against the one before", async () => {
    await card();
    const blocks = all("daily-funnel-creative");
    expect(blocks.map((b) => b.querySelector('[data-testid="daily-funnel-creative-name"]')?.textContent)).toEqual([
      "winter_made_up · ad_b",
      "winter_made_up · ad_a",
    ]);
    const first = blocks[0];
    expect(first.textContent).toContain("1,200 landings");
    expect(first.textContent).toContain("meta · paid");
    expect(first.textContent).toContain("2 days, Dec 29 to Dec 30");
    const step = (block: HTMLElement, to: string) => block.querySelector<HTMLElement>(`[data-testid="daily-funnel-creative-step-${to}"]`);
    expect(step(first, "card_1_tap")?.textContent).toBe("Card 1 tap40.0%480 of 1,200");
    expect(step(first, "card_2")?.textContent).toBe("Card 250.0%235 of 470");
    expect(step(first, "five_card_result")?.textContent).toBe("Score95.2%200 of 210");
    expect(step(first, "five_card_share")?.textContent).toBe("Friend link5.0%10 of 200");
    expect(step(first, "card_1_tap")?.title).toBe("Card 1 tap, out of Landing");
    // Eight steps after the landing, for every ad.
    expect(first.querySelectorAll('[data-testid^="daily-funnel-creative-step-"]')).toHaveLength(8);
    expect(step(blocks[1], "card_1_tap")?.textContent).toBe("Card 1 tap80.0%160 of 200");
  });

  it("marks the step that kept the least, and never the friend link", async () => {
    await card();
    const [adB, adA] = all("daily-funnel-creative");
    // Ad B loses most at the first tap (40.0% kept); its friend link at 5.0% is a choice, not a drop.
    expect(adB.querySelector('[data-biggest-drop="true"]')?.getAttribute("data-testid")).toBe("daily-funnel-creative-step-card_1_tap");
    expect(adB.querySelectorAll('[data-biggest-drop="true"]')).toHaveLength(1);
    expect(adB.querySelector('[data-testid="daily-funnel-creative-biggest-drop"]')?.textContent).toBe(
      "Biggest drop: Landing → Card 1 tap, 40.0% kept",
    );
    // Ad A loses most between card 1 and card 2 (75.0% kept).
    expect(adA.querySelector('[data-biggest-drop="true"]')?.getAttribute("data-testid")).toBe("daily-funnel-creative-step-card_2");
    expect(adA.querySelector('[data-biggest-drop="true"]')?.className).toContain("border-accent-danger/50");
  });

  it("names the worst step by the rule, on its own", () => {
    expect(biggestAdjacentDrop(AD_A)?.to_step).toBe("card_2");
    // Nothing lost anywhere, or nothing measured: no drop to name.
    expect(biggestAdjacentDrop(ad("flat", [10, 10, 10, 10, 10, 10, 10, 10, 1]))).toBeNull();
    expect(biggestAdjacentDrop(ad("dark", [null, null, null, null, null, null, null, null, null]))).toBeNull();
    expect(biggestAdjacentDrop(ad("empty", [0, 0, 0, 0, 0, 0, 0, 0, 0]))).toBeNull();
    // A step no day counted is skipped, not read as everyone lost.
    expect(biggestAdjacentDrop(ad("part", [100, null, 90, 45, 45, 45, 45, 45, 0]))?.to_step).toBe("card_2");
    // Two steps that kept the same share: the one that lost more counts.
    expect(biggestAdjacentDrop(ad("tie", [100, 50, 50, 25, 25, 25, 25, 25, 0]))?.to_step).toBe("card_1_tap");
    expect(biggestAdjacentDrop(ad("tie2", [100, 100, 50, 50, 25, 25, 25, 25, 0]))?.to_step).toBe("card_1");
    // More reached a step than the one before it (a reload can count twice): not a drop.
    expect(biggestAdjacentDrop(ad("more", [10, 12, 12, 12, 12, 12, 12, 12, 0]))).toBeNull();
    // A step marked as not counted is never the drop, whatever numbers came with it.
    const marked = ad("marked", [100, 90, 90, 90, 90, 90, 90, 90, 0]);
    marked.transitions[2] = { ...marked.transitions[2], available: false, from_count: 90, to_count: 9, retain_pct: 10 };
    expect(biggestAdjacentDrop(marked)?.to_step).toBe("card_1_tap");
  });

  it("says a step is not counted yet instead of showing a nought", async () => {
    await card({ data: data({ creatives: [ad("ad_old", [80, null, 40, 20, null, null, 8, null, null])] }) });
    const block = all("daily-funnel-creative")[0];
    const step = (to: string) => block.querySelector<HTMLElement>(`[data-testid="daily-funnel-creative-step-${to}"]`);
    expect(step("card_1_tap")?.textContent).toBe("Card 1 tap—Not counted yet");
    expect(step("card_1")?.textContent).toBe("Card 1—Not counted yet");
    expect(step("card_2")?.textContent).toBe("Card 250.0%20 of 40");
    expect(step("five_card_result")?.textContent).toBe("Score—Not counted yet");
    // Counted, with nothing before it: no share to show, but it is not "not counted".
    await card({ data: data({ creatives: [ad("ad_none", [0, 0, 0, 0, 0, 0, 0, 0, 0])] }) });
    expect(all("daily-funnel-creative")[0].querySelector('[data-testid="daily-funnel-creative-step-card_1_tap"]')?.textContent).toBe(
      "Card 1 tap—0 of 0",
    );
  });

  it("says which of an ad's days are from the older flow", async () => {
    await card({
      data: data({
        creatives: [
          ad("ad_a", [9, 9, 9, 9, 9, 9, 9, 9, 0], { days_before_paid_flow: 2, active_days: 3, first_day: "2026-12-27" }),
          ad("ad_b", [9, 9, 9, 9, 9, 9, 9, 9, 0], { days_before_paid_flow: 1 }),
          ad("ad_c", [9, 9, 9, 9, 9, 9, 9, 9, 0]),
        ],
      }),
    });
    const notes = all("daily-funnel-creative").map((b) => b.querySelector('[data-testid="daily-funnel-creative-older-days"]')?.textContent ?? null);
    expect(notes).toEqual([
      "2 of its days are from before Dec 29, when the paid flow last changed.",
      "1 of its days is from before Dec 29, when the paid flow last changed.",
      null,
    ]);
  });

  it("names an ad by its campaign and its own tag, whichever it has", () => {
    expect(creativeName({ utm_campaign: "winter_made_up", utm_content: "ad_a" })).toBe("winter_made_up · ad_a");
    expect(creativeName({ utm_campaign: "winter_made_up", utm_content: "none" })).toBe("winter_made_up");
    expect(creativeName({ utm_campaign: "none", utm_content: "ad_a" })).toBe("ad_a");
    expect(creativeName({ utm_campaign: "none", utm_content: "none" })).toBe("No campaign or ad named");
    expect(formatKept(null)).toBe("—");
    expect(formatKept(Number.NaN)).toBe("—");
    expect(formatKept(66.666)).toBe("66.7%");
  });

  it("says so when nothing was counted, and draws nothing for a server that sends no ads", async () => {
    await card({ data: data({ creatives: [] }) });
    expect(find("daily-funnel-creatives")?.textContent).toContain("No visits counted for this choice yet.");
    expect(all("daily-funnel-creative")).toHaveLength(0);
    await card({ data: data({ creatives: undefined }) });
    expect(find("daily-funnel-creatives")).toBeNull();
    // The rest of the card is still there.
    expect(find("daily-funnel-per-card-dropoff")).not.toBeNull();
  });

  it("stays inside a phone's width: four steps to a row, and nothing with a fixed wide width", async () => {
    await card();
    const block = find("daily-funnel-creatives")!;
    expect(block.className).toContain("min-w-0");
    const grid = all("daily-funnel-creative")[0].querySelector("div.grid")!;
    expect(grid.className).toContain("grid-cols-4");
    expect(grid.className).toContain("lg:grid-cols-8");
    expect(block.innerHTML).not.toMatch(/min-w-\[\d/);
    expect(block.innerHTML).not.toMatch(/whitespace-nowrap/);
    // The counts under a step wrap and are never cut off: "480 of 1,200" is read whole on a phone.
    for (const counts of all("daily-funnel-creative-counts")) {
      expect(counts.className).toContain("break-words");
      expect(counts.className).not.toContain("truncate");
    }
    expect(all("daily-funnel-creative-counts").length).toBeGreaterThan(0);
    // A long name wraps; a step's label is cut, never pushed wide.
    expect(find("daily-funnel-creative-name")?.className).toContain("break-words");
    // Design tokens only.
    expect(block.innerHTML).not.toMatch(/#[0-9a-fA-F]{3,6}\b|\b(?:bg|text|border)-(?:gray|red|green|slate|zinc|white|black)\b/);
  });

  it("is drawn standing alone too", async () => {
    await act(async () => root.render(<DailyFunnelCreativeTable creatives={[AD_A]} paidFlowSince="2026-12-29" />));
    expect(all("daily-funnel-creative")).toHaveLength(1);
  });

  // --- the windows -----------------------------------------------------------------------------

  it("offers today, 7 days and 14 days, and the days since the paid flow last changed", async () => {
    const onDays = jest.fn();
    await card({ todayPt: "2027-01-02", onDaysChange: onDays });
    expect(options("Daily funnel window")).toEqual([
      ["1", "Today (PT)"],
      ["7", "Last 7 PT days"],
      ["14", "Last 14 PT days"],
      ["5", "Since Dec 29 (paid flow as now)"],
    ]);
    expect(select("Daily funnel window")?.value).toBe("7");
    await choose(select("Daily funnel window"), "5");
    expect(onDays).toHaveBeenLastCalledWith(5);
    await choose(select("Daily funnel window"), "14");
    expect(onDays).toHaveBeenLastCalledWith(14);
  });

  it("counts the days since from today in Pacific Time when it is not told the day", async () => {
    // 11:30 PM on Jan 2 in Pacific Time, already Jan 3 in UTC: five days since Dec 29, not six.
    jest.setSystemTime(new Date("2027-01-03T07:30:00Z"));
    await card({ todayPt: undefined });
    expect(options("Daily funnel window").map(([value]) => value)).toEqual(["1", "7", "14", "5"]);
  });

  test.each([
    ["the day is one of the listed windows", "2026-12-29", ["1", "7", "14"]],
    ["it is exactly 7 days", "2027-01-04", ["1", "7", "14"]],
    ["it is exactly 14 days", "2027-01-11", ["1", "7", "14"]],
    ["the change is still to come", "2026-12-28", ["1", "7", "14"]],
    ["it is farther back than the server reads", "2027-01-28", ["1", "7", "14"]],
    ["it is the last day the server reaches", "2027-01-27", ["1", "7", "14", "30"]],
    ["it is three days", "2026-12-31", ["1", "7", "14", "3"]],
  ])("the since window is its own choice only when it is not already one: %s", async (_name, today, values) => {
    await card({ todayPt: today });
    expect(options("Daily funnel window").map(([value]) => value)).toEqual(values);
  });

  it("still shows a window that is not one of the choices", async () => {
    await card({ days: 10 });
    expect(select("Daily funnel window")?.value).toBe("10");
    expect(options("Daily funnel window").at(-1)).toEqual(["10", "Last 10 PT days"]);
    // The since window, when it is the one chosen, is not listed twice.
    await card({ days: 3 });
    expect(options("Daily funnel window").map(([value]) => value)).toEqual(["1", "7", "14", "3"]);
    expect(select("Daily funnel window")?.selectedOptions[0].textContent).toBe("Since Dec 29 (paid flow as now)");
  });

  it("counts the days since a day, both ends in", () => {
    expect(daysSince("2026-12-29", "2026-12-29")).toBe(1);
    expect(daysSince("2026-12-29", "2026-12-31")).toBe(3);
    expect(daysSince("2026-12-29", "2027-01-08")).toBe(11);
    expect(daysSince("2026-12-29", "2026-12-28")).toBeNull();
    expect(daysSince("2026-12-29", "2027-01-27")).toBe(DAILY_FUNNEL_MAX_DAYS);
    expect(daysSince("2026-12-29", "2027-01-28")).toBeNull();
    expect(daysSince("not a day", "2027-01-01")).toBeNull();
    expect(PAID_FLOW_SINCE).toBe("2026-12-29");
  });

  it("reads today in Pacific Time", () => {
    // 07:30 UTC on Jan 1 is still Dec 31 in Pacific Time; 08:30 UTC is Jan 1.
    expect(pacificToday(new Date("2027-01-01T07:30:00Z"))).toBe("2026-12-31");
    expect(pacificToday(new Date("2027-01-01T08:30:00Z"))).toBe("2027-01-01");
    // In summer the day turns an hour earlier by the clock in UTC.
    expect(pacificToday(new Date("2027-07-01T06:59:00Z"))).toBe("2027-06-30");
    expect(pacificToday(new Date("2027-07-01T07:01:00Z"))).toBe("2027-07-01");
  });

  it("says when the window reaches back before the paid flow changed", async () => {
    await card({ data: data({ days_before_paid_flow: 4 }), todayPt: "2026-12-31" });
    expect(find("daily-funnel-older-flow-note")?.textContent).toBe(
      "4 days of this window are from before Dec 29 PT, when what a paid visitor sees last changed (both answers clear on card 2, a score after five cards). Ads compared across that day are not on the same flow. Choose a window of 3 days or fewer to leave those days out.",
    );
    await card({ data: data({ days_before_paid_flow: 1 }), todayPt: "2026-12-29" });
    expect(find("daily-funnel-older-flow-note")?.textContent).toContain("1 day of this window is from before Dec 29 PT");
    expect(find("daily-funnel-older-flow-note")?.textContent).toContain("Choose a window of 1 day or fewer");
    await card({ data: data({ days_before_paid_flow: 0 }) });
    expect(find("daily-funnel-older-flow-note")).toBeNull();
    await card({ data: data({ days_before_paid_flow: undefined }) });
    expect(find("daily-funnel-older-flow-note")).toBeNull();
    // The server's day wins over the one built in.
    await card({ data: data({ days_before_paid_flow: 2, paid_flow_since: "2027-01-03" }), todayPt: "2027-01-04" });
    expect(find("daily-funnel-older-flow-note")?.textContent).toContain("from before Jan 3 PT");
    expect(options("Daily funnel window").at(-1)).toEqual(["2", "Since Jan 3 (paid flow as now)"]);
  });

  // --- one ad ------------------------------------------------------------------------------------

  it("offers a choice of ad only where the page can act on it", async () => {
    await card();
    expect(select("Filter by utm_content")).toBeNull();
    const onAd = jest.fn();
    await card({ utmContent: "", onUtmContentChange: onAd });
    expect(options("Filter by utm_content")).toEqual([
      ["", "All ads"],
      ["ad_a", "ad_a"],
      ["ad_b", "ad_b"],
    ]);
    await choose(select("Filter by utm_content"), "ad_b");
    expect(onAd).toHaveBeenLastCalledWith("ad_b");
    await choose(select("Filter by utm_content"), "");
    expect(onAd).toHaveBeenLastCalledWith("");
    // The other four choices are still there.
    for (const label of ["Daily funnel window", "Filter by utm_source", "Filter by utm_campaign", "Filter by device class"]) {
      expect(select(label)).not.toBeNull();
    }
  });

  it("keeps the ad chosen in the list when the campaign chosen no longer has it", async () => {
    await card({ utmContent: "ad_z", onUtmContentChange: jest.fn() });
    expect(select("Filter by utm_content")?.value).toBe("ad_z");
    expect(options("Filter by utm_content").map(([value]) => value)).toEqual(["", "ad_z", "ad_a", "ad_b"]);
    // A server from before the list: only "All ads" and what is chosen.
    await card({ utmContent: "", onUtmContentChange: jest.fn(), data: data({ filters: { utm_sources: [], utm_campaigns: [], device_classes: [] } }) });
    expect(options("Filter by utm_content")).toEqual([["", "All ads"]]);
  });
});
