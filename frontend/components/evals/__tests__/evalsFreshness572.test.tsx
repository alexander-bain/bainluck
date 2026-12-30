/** @jest-environment jsdom */
import { act } from "react";
import { createRoot, hydrateRoot } from "react-dom/client";
import { TextDecoder, TextEncoder } from "node:util";

import TopScreen from "@/components/evals/TopScreen";
import TestLibrary from "@/components/evals/TestLibrary";
import { ChecksPicture } from "@/components/evals/Topics";
import Watchers from "@/components/evals/Watchers";
import { buildAdminEvalRows } from "@/lib/evals/programRows";
import { loadScoreboard } from "@/lib/evals/scoreboard";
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
    jest.setSystemTime(new Date("2026-12-23T13:00:00Z"));
  });

  afterEach(() => {
    jest.useRealTimers();
  });

  it("never counts overdue watchers as working now and labels stale rows Overdue", () => {
    const base = loadWatchers()!;
    const list: WatcherList = {
      ...base,
      watchers: base.watchers.map((w) =>
        w.id === "grid-sentinel-daily" && w.verdict
          ? { ...w, verdict: { ...w.verdict, runAt: "2026-12-13T07:28:50Z" } }
          : w
      ),
    };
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

  it("renders reconciled guess_card_quality family and registry counts across public and admin views without counting missing results as passed", () => {
    const board = loadScoreboard()!;
    const watchers = loadWatchers()!;
    const top = mount(
      <TopScreen
        forward={{ status: "unavailable" }}
        study={null}
        results={null}
        board={board}
        watchers={watchers}
      />
    );
    const lib = mount(<TestLibrary board={board} />);
    try {
      expect(top.el.textContent).toContain("40 of 40");
      expect(lib.el.textContent).toContain("114");
      expect(lib.el.textContent).toContain("11");
      expect(lib.el.textContent).toContain("10 unregistered");

      // Separate run-result (Nov 3) vs inventory (Dec 22) citations.
      const recLine = lib.el.querySelector('[data-testid="evals-library-recorded"]');
      expect(recLine?.textContent).toContain("Nov 3");
      expect(recLine?.textContent).toContain("54470c89fd");
      const invLine = lib.el.querySelector('[data-testid="evals-library-inventory-source"]');
      expect(invLine?.textContent).toContain("Dec 22");
      expect(invLine?.textContent).toContain("f265e6290c");
      expect(invLine?.querySelector("a")?.getAttribute("href")).toContain(
        "/blob/f265e6290c/backend/scripts/evals/eval_registry.json"
      );

      // Summary inventory figures keep Dec 22 eval_registry.json; unregistered cites Dec 30 script directory.
      const summaryFigures = Array.from(
        lib.el.querySelectorAll('[data-testid="evals-library-inventory-source"] ~ p [data-evals-figure]')
      );
      expect(summaryFigures.map((n) => n.getAttribute("data-value"))).toEqual(["114", "11", "100", "10"]);
      for (const fig of summaryFigures.slice(0, 3)) {
        expect(fig.getAttribute("data-truth")).toBe("reviewed");
        expect(fig.getAttribute("data-as-of")).toBe("2026-12-22");
        expect(fig.getAttribute("data-source")).toContain(
          "/blob/f265e6290c/backend/scripts/evals/eval_registry.json"
        );
      }
      expect(summaryFigures[3].getAttribute("data-value")).toBe("10");
      expect(summaryFigures[3].getAttribute("data-truth")).toBe("reviewed");
      expect(summaryFigures[3].getAttribute("data-as-of")).toBe("2026-12-30");
      expect(summaryFigures[3].getAttribute("data-source")).toContain(
        "/tree/ae8ec70d14/backend/scripts/evals"
      );
      const unregLink = lib.el.querySelector('a[data-unregistered-sha="ae8ec70d14"]');
      expect(unregLink).not.toBeNull();
      expect(unregLink?.getAttribute("href")).toContain("/tree/ae8ec70d14/backend/scripts/evals");
      expect(unregLink?.parentElement?.textContent).toContain("Dec 30");
      expect(unregLink?.parentElement?.textContent).toContain("ae8ec70d14");

      const row = lib.el.querySelector('[data-family="guess_card_quality"]');
      expect(row).not.toBeNull();
      expect(row?.textContent).toContain("Daily game card quality");
      expect(row?.textContent).toContain("0 passed, 0 failed");
      expect(row?.textContent).toContain("1 of its 1 check has no recorded run.");
      expect(row?.textContent).toContain("1 check.");
      expect(row?.textContent).not.toContain("1 checks");

      const rowFigures = Array.from(row!.querySelectorAll("[data-evals-figure]"));
      const invRowFigs = rowFigures.filter((n) => n.getAttribute("data-truth") === "reviewed");
      const runRowFigs = rowFigures.filter((n) => n.getAttribute("data-truth") === "last_run");
      expect(invRowFigs.map((n) => n.getAttribute("data-value"))).toEqual(["208", "1", "1", "1"]);
      for (const fig of invRowFigs) {
        expect(fig.getAttribute("data-as-of")).toBe("2026-12-22");
        expect(fig.getAttribute("data-source")).toContain(
          "/blob/f265e6290c/backend/scripts/evals/eval_registry.json"
        );
      }
      expect(runRowFigs.map((n) => n.getAttribute("data-value"))).toEqual(["0", "0"]);
      for (const fig of runRowFigs) {
        expect(fig.getAttribute("data-as-of")).toBe("2026-11-03");
        expect(fig.getAttribute("data-source")).toContain(
          "/blob/82b61ab815/backend/scripts/evals/scoreboard_record.json"
        );
      }

      const adminRows = buildAdminEvalRows({
        forward: { status: "unavailable" },
        scoreboard: board,
        watchers,
        now: new Date("2026-12-23T01:00:00Z"),
      });
      const invItem = adminRows
        .find((r) => r.id === "code-checks")
        ?.breakdown?.items.find((i) => i.label === "Test library inventory");
      expect(invItem).toBeDefined();
      expect(invItem?.value).toBe("114 registered in 11 families");
      expect(invItem?.note).toContain("10 unregistered (Dec 30)");
      expect(invItem?.note).toContain("53 without a recorded run");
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
    jest.setSystemTime(new Date("2026-12-25T15:12:05Z")); // 1s before matching-reconciliation 48h expiry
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
    jest.setSystemTime(new Date("2026-12-23T13:00:00Z"));
    if (!globalThis.TextEncoder) {
      Object.assign(globalThis, { TextEncoder, TextDecoder });
    }
    const { renderToString } = require("react-dom/server") as typeof import("react-dom/server");
    const html = renderToString(node);

    // Hydrate 1 second past the last watcher's 48-hour boundary on Dec 25 UTC.
    jest.setSystemTime(new Date("2026-12-25T15:12:07Z"));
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
