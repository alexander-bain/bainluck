/** @jest-environment jsdom */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

jest.mock("swr", () => ({
  __esModule: true,
  default: jest.fn(),
}));

import useSWR from "swr";
import { AdminFunnelSummarySection } from "@/components/admin/AdminEvalsStrip";
import type { FunnelSummaryInput } from "@/lib/evals/programRows";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const useSWRMock = useSWR as jest.Mock;

const MADE_UP_FUNNEL_FIXTURE: FunnelSummaryInput = {
  window_days: 7,
  start_day: "2026-12-02",
  end_day: "2026-12-08",
  available: true,
  steps: [
    "arrived",
    "first_card_answered",
    "easy_finished",
    "all_fifteen_finished",
    "invite_sent",
    "opened_next_day",
    "opened_within_week",
    "account_yes",
  ],
  doors: [
    {
      door: "G",
      totals: {
        arrived: 30,
        first_card_answered: 24,
        easy_finished: 18,
        all_fifteen_finished: 12,
        invite_sent: 6,
        opened_next_day: 5,
        opened_within_week: 7,
        account_yes: 4,
      },
      per_day: [],
    },
    {
      door: "E",
      totals: { arrived: 5, first_card_answered: 0, all_fifteen_finished: 0 },
      per_day: [],
    },
  ],
  campaigns: [
    {
      campaign: "m01",
      totals: {
        arrived: 20,
        first_card_answered: 16,
        easy_finished: 12,
        all_fifteen_finished: 8,
        invite_sent: 4,
        opened_next_day: 3,
        opened_within_week: 5,
        account_yes: 2,
      },
      by_door: {
        G: {
          arrived: 20,
          first_card_answered: 16,
          easy_finished: 12,
          all_fifteen_finished: 8,
          invite_sent: 4,
          opened_next_day: 3,
          opened_within_week: 5,
          account_yes: 2,
        },
      },
    },
    {
      campaign: "invite",
      totals: {
        arrived: 10,
        first_card_answered: 8,
        easy_finished: 6,
        all_fifteen_finished: 4,
        invite_sent: 2,
        opened_next_day: 2,
        opened_within_week: 2,
        account_yes: 2,
      },
      by_door: {
        G: {
          arrived: 10,
          first_card_answered: 8,
          easy_finished: 6,
          all_fifteen_finished: 4,
          invite_sent: 2,
          opened_next_day: 2,
          opened_within_week: 2,
          account_yes: 2,
        },
      },
    },
    {
      campaign: "test",
      totals: { arrived: 5 },
      by_door: {
        E: { arrived: 5 },
      },
    },
    {
      campaign: "post1",
      totals: {},
      by_door: {},
    },
  ],
};

describe("AdminFunnelSummarySection Gap 4 campaign x door x step table (#15210)", () => {
  let host: HTMLDivElement;
  let root: Root | null = null;

  beforeEach(() => {
    host = document.createElement("div");
    document.body.appendChild(host);
    useSWRMock.mockReset();
  });

  afterEach(async () => {
    await act(async () => {
      root?.unmount();
    });
    root = null;
    host.remove();
  });

  it("renders campaign rows with arrived shares, all row, door filter, and three footer ratios using made-up counts", async () => {
    useSWRMock.mockReturnValue({
      data: MADE_UP_FUNNEL_FIXTURE,
      error: undefined,
      isLoading: false,
    });

    await act(async () => {
      root = createRoot(host);
      root.render(<AdminFunnelSummarySection secret="test-secret" />);
    });

    const tableSection = host.querySelector('[data-testid="admin-funnel-campaigns"]');
    expect(tableSection).not.toBeNull();

    // Non-zero campaigns shown; all-zero campaign ("post1") omitted; "all" row present.
    expect(host.querySelector('tr[data-campaign-row="m01"]')).not.toBeNull();
    expect(host.querySelector('tr[data-campaign-row="invite"]')).not.toBeNull();
    expect(host.querySelector('tr[data-campaign-row="test"]')).not.toBeNull();
    expect(host.querySelector('tr[data-campaign-row="post1"]')).toBeNull();
    const allRow = host.querySelector('tr[data-campaign-row="all"]');
    expect(allRow).not.toBeNull();
    expect(allRow?.textContent).toContain("35 (100%)");
    expect(allRow?.textContent).toContain("24 (69%)");
    expect(allRow?.textContent).toContain("12 (34%)");

    // Ratios:
    // invites per finisher = 6 / 12 = 0.50
    // arrivals per invite = 10 / 6 = 1.67
    // new finishers per finisher = 4 / 12 = 0.33
    const ratios = host.querySelector('[data-testid="admin-funnel-campaign-ratios"]');
    expect(ratios?.textContent).toContain("Invites per finisher: 0.50");
    expect(ratios?.textContent).toContain("Arrivals per invite: 1.67");
    expect(ratios?.textContent).toContain("New finishers per finisher: 0.33");

    // Switching door to E filters out m01 & invite (G-only) and shows — for zero denominators.
    const select = host.querySelector('select[aria-label="Campaign door filter"]') as HTMLSelectElement;
    expect(select).not.toBeNull();
    await act(async () => {
      const valueSetter = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value")?.set;
      valueSetter?.call(select, "E");
      select.dispatchEvent(new Event("change", { bubbles: true }));
    });

    expect(host.querySelector('tr[data-campaign-row="test"]')).not.toBeNull();
    expect(host.querySelector('tr[data-campaign-row="m01"]')).toBeNull();
    expect(host.querySelector('tr[data-campaign-row="invite"]')).toBeNull();
    expect(ratios?.textContent).toContain("Invites per finisher: —");
    expect(ratios?.textContent).toContain("Arrivals per invite: —");
    expect(ratios?.textContent).toContain("New finishers per finisher: —");
  });
});
