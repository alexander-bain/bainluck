/**
 * @jest-environment jsdom
 *
 * #15210: a yes or a no to an account is counted with the moment that asked for it,
 * from a closed list of four, under the door the person came in by. Counts only: no
 * name, no account, no device.
 */
import fs from "fs";
import path from "path";
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

jest.mock("@/lib/firebase", () => ({ preloadFirebaseAuth: jest.fn(async () => {}) }));
jest.mock("@/hooks/useAuth", () => ({ SIGNED_IN_MARKER: "bainluck_previouslySignedIn" }));
jest.mock("swr", () => ({ __esModule: true, default: jest.fn() }));

import useSWR from "swr";
import AccountPitchCard from "@/components/AccountPitchCard";
import { AdminFunnelSummarySection } from "@/components/admin/AdminEvalsStrip";
import type { AccountPitchMoment } from "@/lib/accountPitchMoments";
import { _resetFunnelQueueForTest, FUNNEL_STEPS, recordAccountAnswer } from "@/lib/funnelCount";

import { playSource } from "./helpers/playSource";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const MOMENTS: AccountPitchMoment[] = ["first_pin", "first_guess_finish", "discover_like", "my_stuff"];
const FRONTEND_ROOT = path.join(__dirname, "..");

let host: HTMLDivElement;
let root: Root;
let sent: Array<{ step: string; door: string; campaign: string }>;

/** A device that first came in by these doors, long before today. */
const cameInBy = (doors: Partial<Record<"G" | "E", string>>) => {
  for (const [door, day] of Object.entries(doors)) localStorage.setItem(`bl_608a_first_open_day_pt_${door}`, day);
};
const goesThrough = async () => localStorage.setItem("bainluck_previouslySignedIn", "true");
const isClosed = async () => {};

async function card(moment: AccountPitchMoment, signIn: () => Promise<void>, onDismiss = jest.fn()) {
  await act(async () =>
    root.render(
      <AccountPitchCard moment={moment} onSignInGoogle={signIn} onSignInApple={signIn} onDismiss={onDismiss} />,
    ),
  );
  return async (label: string) => {
    const button = Array.from(host.querySelectorAll("button")).find((b) => b.textContent?.startsWith(label));
    await act(async () => button!.click());
    await act(async () => {
      await Promise.resolve();
    });
  };
}

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  _resetFunnelQueueForTest();
  sent = [];
  global.fetch = jest.fn(async (_url: string, init?: RequestInit) => {
    const body = JSON.parse(String(init?.body));
    sent.push(...(body.items ?? [body]));
    return { ok: true, status: 202, json: async () => ({}) } as Response;
  }) as unknown as typeof fetch;
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
});

afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
});

describe("#15210: answers to an account ask, by the moment that asked", () => {
  it.each(MOMENTS)("counts a sign-in that goes through from %s, once", async (moment) => {
    cameInBy({ G: "2024-11-01" });
    localStorage.setItem("bl_617a_first_campaign", "m07");
    const tap = await card(moment, goesThrough);
    await tap("Continue with Google");
    await tap("Continue with Apple");
    expect(sent.map((s) => [s.door, s.step, s.campaign])).toEqual([
      ["G", "account_yes", "m07"],
      ["G", `account_yes_${moment}`, "m07"],
    ]);
  });

  it("counts nothing when the sign-in window is closed", async () => {
    cameInBy({ G: "2024-11-01" });
    const tap = await card("first_pin", isClosed);
    await tap("Continue with Google");
    expect(sent).toEqual([]);
  });

  it("counts Not now as a no for that moment, and still closes the card", async () => {
    cameInBy({ E: "2024-11-01" });
    const onDismiss = jest.fn();
    const tap = await card("discover_like", isClosed, onDismiss);
    await tap("Not now");
    expect(sent.map((s) => [s.door, s.step])).toEqual([
      ["E", "account_no"],
      ["E", "account_no_discover_like"],
    ]);
    expect(onDismiss).toHaveBeenCalledTimes(1);
  });

  it("uses the door the person came in by first, and counts nobody who used neither", () => {
    expect(recordAccountAnswer("my_stuff", "no")).toBe(false);
    cameInBy({ G: "2024-11-09", E: "2024-11-02" });
    expect(recordAccountAnswer("my_stuff", "no")).toBe(true);
    expect(new Set(sent.map((s) => s.door))).toEqual(new Set(["E"]));
  });

  it("has a yes and a no for each of the four moments, and each moment has a place that asks", () => {
    const wanted = ["yes", "no"].flatMap((answer) => MOMENTS.map((m) => `account_${answer}_${m}`));
    expect(FUNNEL_STEPS.filter((s) => /^account_(yes|no)_/.test(s))).toEqual(wanted);
    const read = (file: string) => fs.readFileSync(path.join(FRONTEND_ROOT, file), "utf8");
    expect(read("components/FirstPinAccountPitchHost.tsx")).toContain('moment="first_pin"');
    expect(read("components/discover/SignInToPersonalizeInvite.tsx")).toContain('moment="discover_like"');
    expect(read("app/my-stuff/page.tsx")).toContain('moment="my_stuff"');
    // The game's result asks in its own words; no account button there goes uncounted.
    const game = playSource("app/guess/DailyGame.tsx");
    const asks = game.split('acceptReturnAsk("account");').slice(1).map((after) => after.trimStart().split("\n")[0]);
    // Apple and Google in each of three places: the AI bots' record, the stats card and the checklist for tomorrow.
    expect(asks).toHaveLength(6);
    for (const line of asks) expect(line).toContain('signInFromMoment("first_guess_finish"');
  });
});

describe("#15210: the campaign table on the admin page", () => {
  it("splits the yes by moment, each as a share of the people it asked", async () => {
    const counts = {
      arrived: 40,
      all_fifteen_finished: 10,
      account_yes: 6,
      account_yes_first_guess_finish: 2,
      account_yes_first_pin: 3,
      account_no_first_pin: 9,
      account_yes_discover_like: 1,
      account_no_discover_like: 1,
    };
    (useSWR as jest.Mock).mockReturnValue({
      data: {
        window_days: 7,
        start_day: "2024-11-09",
        end_day: "2024-11-15",
        available: true,
        steps: Object.keys(counts),
        doors: [{ door: "G", totals: counts, per_day: [] }],
        campaigns: [{ campaign: "m07", totals: counts, by_door: { G: counts } }],
      },
    });
    await act(async () => root.render(<AdminFunnelSummarySection secret="made-up" />));
    const table = host.querySelector('[data-testid="admin-funnel-campaigns"] table')!;
    const heads = Array.from(table.querySelectorAll("th")).map((th) => th.textContent);
    for (const row of ["m07", "all"]) {
      const cells = Array.from(table.querySelectorAll(`tr[data-campaign-row="${row}"] td`)).map((td) => td.textContent);
      const cell = (head: string) => cells[heads.indexOf(head)];
      expect(cell("Account yes")).toBe("6 (15%)");
      expect(cell("Yes after the game, of finishers")).toBe("2 (20%)");
      expect(cell("Yes after a first pin, of answers")).toBe("3 (25%)");
      expect(cell("Yes after a Discover like, of answers")).toBe("1 (50%)");
      expect(cell("Yes in My Stuff, of answers")).toBe("0 (—)");
    }
  });
});
