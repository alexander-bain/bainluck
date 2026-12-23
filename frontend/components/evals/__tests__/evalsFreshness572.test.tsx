/** @jest-environment jsdom */
import { act } from "react";
import { createRoot, hydrateRoot } from "react-dom/client";
import { TextDecoder, TextEncoder } from "node:util";

import TopScreen from "@/components/evals/TopScreen";
import TestLibrary from "@/components/evals/TestLibrary";
import { ChecksPicture } from "@/components/evals/Topics";
import Watchers from "@/components/evals/Watchers";
import { loadScoreboard, type Scoreboard } from "@/lib/evals/scoreboard";
import { loadWatchers, type WatcherList } from "@/lib/evals/watchers";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function mount(node: React.ReactElement): { el: HTMLElement; unmount: () => void } {
  const el = document.createElement("div");
  document.body.appendChild(el);
  const root = createRoot(el);
  act(() => {
    root.render(node);
  });
  return {
    el,
    unmount: () => {
      act(() => root.unmount());
      el.remove();
    },
  };
}

describe("TopScreen and Watchers overdue rendering (Call 572)", () => {
  beforeEach(() => {
    jest.useFakeTimers();
    jest.setSystemTime(new Date("2026-12-23T01:00:00Z"));
  });

  afterEach(() => {
    jest.useRealTimers();
  });

  it("never counts overdue watchers as working now and labels stale rows Overdue", () => {
    const list = loadWatchers()!;
    const top = mount(
      <TopScreen
        forward={{ status: "unavailable" }}
        study={null}
        results={null}
        watchers={list}
      />
    );
    try {
      const p = top.el.querySelector("[data-watchers-working]");
      expect(p?.getAttribute("data-watchers-working")).toBe("8"); // watchdog, matching, anchor, flow, tournament, horizon, board, schedule
      expect(p?.getAttribute("data-watchers-overdue")).toBe("1");
      expect(p?.textContent).toContain("1 overdue");
      expect(top.el.querySelectorAll('[data-watcher-dot="problems"]')).toHaveLength(8);
      expect(top.el.querySelectorAll('[data-watcher-dot="overdue"]')).toHaveLength(1);
      expect(top.el.querySelectorAll('[data-watcher-dot="unknown"]')).toHaveLength(3);
    } finally {
      top.unmount();
    }

    const table = mount(<Watchers list={list} />);
    try {
      expect(table.el.querySelectorAll('[data-watcher-overdue="true"]')).toHaveLength(1);
      expect(table.el.querySelectorAll("[data-watcher-overdue-chip]")).toHaveLength(1);
      // Original review date stays preserved.
      expect(table.el.querySelector("[data-watchers-refreshed]")?.getAttribute("data-watchers-refreshed")).toBe(
        list.reviewedAt
      );
    } finally {
      table.unmount();
    }
  });

  it("keeps missing watcher evidence visible in ProgramTopSection when watchers are unavailable", () => {
    const board = loadScoreboard()!;
    const view = mount(
      <TopScreen
        forward={{ status: "unavailable" }}
        study={null}
        results={null}
        board={board}
        watchers={null}
      />
    );
    try {
      const missing = view.el.querySelector('[data-watchers-unavailable="true"]');
      expect(missing).not.toBeNull();
      expect(missing?.textContent).toContain("unavailable (missing evidence)");
    } finally {
      view.unmount();
    }
  });

  it("renders drifted guess_card_quality family from the same record without counting missing results as passed", () => {
    const base = loadScoreboard()!;
    const drifted: Scoreboard = {
      ...base,
      families: [
        ...base.families,
        {
          canonical: "guess_card_quality",
          domain: "guess",
          cases: 208,
          unknown_case_counts: [],
          members: [{ name: "guess_card_quality", cases: 208, last_result: null }],
        },
      ],
      registry: { ...base.registry, registered: base.registry.registered + 1 },
    };
    const top = mount(
      <TopScreen
        forward={{ status: "unavailable" }}
        study={null}
        results={null}
        board={drifted}
        watchers={loadWatchers()}
      />
    );
    const lib = mount(<TestLibrary board={drifted} />);
    try {
      expect(top.el.textContent).toContain("40 of 40");
      const row = lib.el.querySelector('[data-family="guess_card_quality"]');
      expect(row).not.toBeNull();
      expect(row?.textContent).toContain("Daily game card quality");
      expect(row?.textContent).toContain("0 passed, 0 failed");
      expect(row?.textContent).toContain("1 of its 1");
      expect(row?.textContent).toContain("no recorded run");
    } finally {
      top.unmount();
      lib.unmount();
    }
  });

  it("recovers working count and clears Overdue chips when fresh runs arrive", () => {
    const base = loadWatchers()!;
    const freshList: WatcherList = {
      ...base,
      watchers: base.watchers.map((w) =>
        w.verdict
          ? { ...w, verdict: { ...w.verdict, runAt: "2026-12-22T12:00:00Z" } }
          : w
      ),
    };
    const top = mount(
      <TopScreen
        forward={{ status: "unavailable" }}
        study={null}
        results={null}
        watchers={freshList}
      />
    );
    try {
      const p = top.el.querySelector("[data-watchers-working]");
      expect(p?.getAttribute("data-watchers-working")).toBe("9");
      expect(p?.getAttribute("data-watchers-overdue")).toBe("0");
      expect(top.el.querySelectorAll('[data-watcher-dot="overdue"]')).toHaveLength(0);
    } finally {
      top.unmount();
    }

    const table = mount(<Watchers list={freshList} />);
    try {
      expect(table.el.querySelectorAll('[data-watcher-overdue="true"]')).toHaveLength(0);
    } finally {
      table.unmount();
    }
  });

  it("updates TopScreen, ChecksPicture, and Watchers in an open tab across the 48-hour boundary", () => {
    jest.setSystemTime(new Date("2026-12-25T00:47:30Z")); // 1s before data-quality-watchdog 48h expiry
    const list = loadWatchers()!;
    const view = mount(
      <div>
        <TopScreen forward={{ status: "unavailable" }} study={null} results={null} watchers={list} />
        <ChecksPicture list={list} />
        <Watchers list={list} />
      </div>
    );
    try {
      expect(view.el.querySelector("[data-watchers-working]")?.getAttribute("data-watchers-working")).toBe("1");
      expect(view.el.querySelector("[data-watchers-overdue]")?.getAttribute("data-watchers-overdue")).toBe("8");
      expect(view.el.querySelectorAll('[data-watcher-overdue="true"]')).toHaveLength(8);
      expect(view.el.querySelector('[data-checks-legend-row="overdue"]')?.textContent).toContain("8");

      act(() => {
        jest.advanceTimersByTime(3000); // 2s past 48h
        document.dispatchEvent(new Event("visibilitychange"));
        window.dispatchEvent(new Event("focus"));
      });

      expect(view.el.querySelector("[data-watchers-working]")?.getAttribute("data-watchers-working")).toBe("0");
      expect(view.el.querySelector("[data-watchers-overdue]")?.getAttribute("data-watchers-overdue")).toBe("9");
      expect(view.el.querySelectorAll('[data-watcher-overdue="true"]')).toHaveLength(9);
      expect(view.el.querySelector('[data-checks-legend-row="overdue"]')?.textContent).toContain("9");
    } finally {
      view.unmount();
    }
  });

  it("hydrates prerendered HTML across the 48-hour boundary with zero React mismatch errors", () => {
    const list = loadWatchers()!;
    const node = (
      <div>
        <TopScreen forward={{ status: "unavailable" }} study={null} results={null} watchers={list} />
        <ChecksPicture list={list} />
        <Watchers list={list} />
      </div>
    );
    jest.setSystemTime(new Date("2026-12-23T01:00:00Z"));
    if (!globalThis.TextEncoder) {
      Object.assign(globalThis, { TextEncoder, TextDecoder });
    }
    const { renderToString } = require("react-dom/server") as typeof import("react-dom/server");
    const html = renderToString(node);

    // Hydrate 1 second past the last watcher's 48-hour boundary on Dec 25 UTC.
    jest.setSystemTime(new Date("2026-12-25T00:47:32Z"));
    const el = document.createElement("div");
    el.innerHTML = html;
    document.body.appendChild(el);
    const errSpy = jest.spyOn(console, "error").mockImplementation(() => {});
    let root: ReturnType<typeof hydrateRoot> | null = null;
    try {
      act(() => {
        root = hydrateRoot(el, node);
      });
      expect(errSpy).not.toHaveBeenCalled();
      expect(el.querySelector("[data-watchers-working]")?.getAttribute("data-watchers-working")).toBe("0");
      expect(el.querySelector("[data-watchers-overdue]")?.getAttribute("data-watchers-overdue")).toBe("9");
      expect(el.querySelectorAll('[data-watcher-overdue="true"]')).toHaveLength(9);
      expect(el.querySelector('[data-checks-legend-row="overdue"]')?.textContent).toContain("9");
    } finally {
      errSpy.mockRestore();
      if (root) act(() => (root as ReturnType<typeof hydrateRoot>).unmount());
      el.remove();
    }
  });
});
