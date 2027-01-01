// The owner's cockpit on /admin: one plain line per problem, nothing said twice, no code
// names, and quick-queue buttons that send what the server needs to accept an answer.
//
// The server decides the colours and the words (tested in backend/tests/integration/
// test_route_admin_cockpit.py). This checks that the page prints them once and adds no alarm.

import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

type Click = () => unknown;
const clicks: Record<string, Click> = {};
jest.mock("react/jsx-runtime", () => {
  const actual = jest.requireActual("react/jsx-runtime");
  const wrap =
    (create: (...a: unknown[]) => unknown) =>
    (type: unknown, props: Record<string, unknown> | null, ...rest: unknown[]) => {
      if (type === "button" && typeof props?.children === "string" && props.onClick) {
        clicks[props.children] = props.onClick as Click;
      }
      return create(type, props, ...rest);
    };
  return { ...actual, jsx: wrap(actual.jsx), jsxs: wrap(actual.jsxs) };
});
jest.mock("@/lib/analytics", () => ({ trackEvent: () => {} }));
jest.mock("@/components/admin/AdminAuthProvider", () => ({ useAdminAuth: () => ({ secret: "s" }) }));

const asked: string[] = [];
let answer: { data?: unknown; error?: unknown; isLoading: boolean };
const mutate = jest.fn(async () => undefined);
jest.mock("swr", () => ({
  __esModule: true,
  default: (key: unknown) => {
    asked.push(JSON.stringify(key));
    return { ...answer, mutate };
  },
}));
const post = jest.fn();
jest.mock("@/lib/adminFetch", () => ({
  ...jest.requireActual("@/lib/adminFetch"),
  adminFetchJSON: (...args: unknown[]) => post(...args),
}));

import AdminCockpit from "@/components/admin/AdminCockpit";
import { AdminApiError } from "@/lib/adminFetch";
import { verdictFailureText } from "@/lib/labelPassSession";

const tile = (over: Record<string, unknown>) => ({
  key: "k",
  label: "Tile",
  value: "1",
  numeric: 1,
  status: "green",
  href: "/admin",
  ...over,
});

const cockpit = (over: Record<string, unknown> = {}) => ({
  generated_at: "2026-01-05T12:00:00Z",
  cached: false,
  health: [],
  waiting_on_you: { source: "fallback", items: [] },
  eval_queue: {
    pending_eval_count: 0,
    pending_eval_sample: [],
    new_bug_reports: 0,
    verdict_endpoint: "/v",
    eval_href: "/e",
    bug_reports_href: "/b",
  },
  ...over,
});

const render = (data?: unknown, error?: unknown, isLoading = false) => {
  answer = { data, error, isLoading };
  return renderToStaticMarkup(<AdminCockpit />);
};
const count = (html: string, text: string) => html.split(text).length - 1;

beforeEach(() => {
  asked.length = 0;
  mutate.mockClear();
  post.mockReset();
});

describe("health tiles", () => {
  it("prints each explanation once in the tile, whatever the colour", () => {
    for (const status of ["green", "amber", "red", "unknown"]) {
      const html = render(
        cockpit({
          health: [
            tile({
              status,
              detail: "every 6h, 4 of 4 runs",
              plain: status === "red" ? "The job has stopped." : null,
              next_step: status === "green" ? null : "See the task table.",
            }),
          ],
        })
      );
      // An amber tile with no plain sentence uses its detail as the line in "Needs attention".
      expect([status, count(html, "every 6h, 4 of 4 runs")]).toEqual([status, status === "amber" ? 2 : 1]);
      expect(count(html, "See the task table.")).toBe(status === "green" ? 0 : 1);
    }
  });

  it("raises nothing for a green daily job and a green grid check", () => {
    const html = render(
      cockpit({
        health: [
          tile({ key: "a", label: "Calibration rebuild (daily)", value: "23.2h ago" }),
          tile({ key: "b", label: "Grid health", value: "All clear", detail: "12 explained" }),
        ],
      })
    );
    expect(html).toContain("all clear");
    expect(html).toContain("Nothing is red or amber");
    expect(html).not.toContain("to handle");
    expect(html).not.toMatch(/accent-danger|kit-warn|hourly/);
  });

  it("an unknown tile asks for a look but is not counted as a problem", () => {
    const html = render(cockpit({ health: [tile({ status: "unknown", value: "Not checked" })] }));
    expect(html).toContain("all clear");
    expect(html).toContain("Open Tile to check.");
  });

  it("says who is on it: tracked, or nobody yet", () => {
    const context = (kind: string) => [
      { label: "MLB", value: "3", kind, note: null, ref: kind === "tracked" ? "#9" : null, url: null },
    ];
    const tracked = render(cockpit({ health: [tile({ status: "amber", context: context("tracked") })] }));
    expect(tracked).toContain("Already being worked on in #9.");
    const nobody = render(cockpit({ health: [tile({ status: "red", context: context("untracked") })] }));
    expect(nobody).toContain("Nobody is working on this yet: MLB 3.");
  });
});

describe("Needs attention", () => {
  const names = ["backfill_combat_wps", "stalled_live_scores", "event_page_opens"];
  const withProblems = (plain: boolean) =>
    cockpit({
      health: [tile({ status: "red", label: "Background jobs", value: "1 failing", technical: names[0],
        plain: "Filling in fight charts has failed 4 times in a row." })],
      data_quality_watchdog: {
        status: "red",
        per_check: [{ name: names[1], plain: plain ? "Live scores have stopped moving" : undefined,
          severity: "P0", message: "m", value: 1, threshold: 0, status: "red", issue: null, issue_url: null }],
      },
      flow_sentinel: {
        status: "red",
        per_flow: [{ flow: names[2], plain: plain ? "Game pages do not open" : undefined, passed: false,
          skipped: false, checked: 9, failing: 2, status: "red", issue: null, issue_url: null }],
      },
    });
  const strip = (html: string) => html.slice(0, html.indexOf("Waiting on you"));

  it("has one plain line for each problem and no code names", () => {
    const html = strip(render(withProblems(true)));
    expect(html).toContain("3 to handle");
    expect(html).toContain("Filling in fight charts has failed 4 times in a row.");
    expect(html).toContain("Live scores have stopped moving.");
    expect(html).toContain("Game pages do not open.");
    expect(html).toContain("2 of the 9 checked failed.");
    for (const name of names) expect(html).not.toContain(name);
  });

  it("still shows no underscores when the server has no words for it", () => {
    const html = strip(render(withProblems(false)));
    expect(html).toContain("stalled live scores.");
    expect(html).toContain("event page opens.");
    expect(html).not.toMatch(/[a-z]_[a-z]/);
  });
});

describe("Quick eval queue", () => {
  const features = { card_fingerprint: "abc", generation: "g1" };
  const row = (over: Record<string, unknown> = {}) => ({
    id: 7, item_name: "Curling cup winner", category: "curling", decision: "llm_proposed_promote",
    created_at: null, ends_at: "2026-01-20T12:00:00Z", features, ...over,
  });
  const withRow = (over?: Record<string, unknown>) =>
    cockpit({ eval_queue: { ...cockpit().eval_queue, pending_eval_count: 1, pending_eval_sample: [row(over)] } });

  it("says when each market ends, and survives one with no end date", () => {
    expect(render(withRow())).toMatch(/Suggested: move up · curling · ends \w{3} 20</);
    const none = render(withRow({ ends_at: null, category: null }));
    expect(none).toContain("Suggested: move up</span>");
  });

  it("never mentions team clusters, and never asks the server for them", () => {
    const html = render(withRow());
    expect(html).not.toMatch(/team clusters/i);
    expect(asked).toEqual([JSON.stringify(["admin-cockpit", "s"])]);
  });

  it.each(["Accept", "Reject", "Skip"])("%s sends back the card tokens the server checks", async (label) => {
    post.mockResolvedValue({ applied: false });
    render(withRow());
    await clicks[label]();
    const [path, , init] = post.mock.calls[0] as [string, string, { body: string }];
    expect(path).toBe("/api/admin/label-pass/verdict");
    expect(JSON.parse(init.body)).toEqual({ decision_id: 7, verdict: label.toLowerCase(), features });
    expect(mutate).toHaveBeenCalledTimes(1);
  });

  it("asks for a fresh list when the server refuses, and says why in words", async () => {
    const refusal = new AdminApiError(409, '{"detail":{"reason":"lifecycle_past"}}');
    post.mockRejectedValue(refusal);
    render(withRow());
    await clicks.Accept();
    expect(mutate).toHaveBeenCalledTimes(1);
    expect(verdictFailureText(refusal)).toBe(
      "Not saved. This market has ended, so there is nothing left to change. Nothing was recorded."
    );
    // No answer is not the same as "not saved".
    expect(verdictFailureText(new TypeError("Load failed"))).toMatch(/may have gone through/);
    expect(verdictFailureText(new AdminApiError(400, "boom"))).toBe("Not saved. Admin API error 400: boom");
  });
});

describe("when there is no answer", () => {
  it("loading, failed, and failed with older numbers are three different pages", () => {
    const loading = render(undefined, undefined, true);
    expect(loading).toContain("Loading cockpit");
    expect(loading).not.toContain("could not be loaded");

    // SWR calls its own retries "loading", which is what left both lines on screen at once.
    const failed = render(undefined, new TypeError("Load failed"), true);
    expect(failed).toContain("The server did not answer in time.");
    expect(failed).toContain("Try again");
    expect(failed).not.toMatch(/Loading cockpit|Load failed/);

    const older = render(cockpit(), new TypeError("Load failed"));
    expect(older).toContain("The latest try failed.");
    expect(older).toContain("Quick eval queue");
    expect(older).not.toContain("could not be loaded");
  });
});
