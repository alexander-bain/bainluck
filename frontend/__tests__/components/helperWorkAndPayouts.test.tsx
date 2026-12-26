/**
 * @jest-environment jsdom
 */
import fs from "node:fs";
import path from "node:path";
import React from "react";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";

const mockFetchJSON = jest.fn();

jest.mock("@/lib/adminFetch", () => ({
  adminFetchJSON: (...args: unknown[]) => mockFetchJSON(...args),
}));

let mockAccessLevel: "owner" | "admin" | "labeler" | "reader" = "owner";

jest.mock("@/components/admin/AdminAuthProvider", () => ({
  __esModule: true,
  useAdminAuth: () => ({
    secret: "owner-token",
    mode: "account",
    email: "owner@example.test",
    accessLevel: mockAccessLevel,
    clearSecret: jest.fn(),
  }),
}));

import HelperWorkAndPayouts, {
  type UnifiedHelperPayoutsResponse,
} from "@/components/admin/HelperWorkAndPayouts";

const SAMPLE_RESPONSE: UnifiedHelperPayoutsResponse = {
  summary: {
    total_owed_cents: 1000,
    total_paid_cents: 0,
    active_helpers_count: 1,
    helpers_count: 1,
  },
  default_helper_rate_cents: 25,
  helpers: [
    {
      user_id: 711,
      display_name: "Casey Example",
      email: "casey@example.test",
      access_level: "admin",
      effective_level: "admin",
      rate_cents: 25,
      rate_is_custom: false,
      owed_cents: 1000,
      lifetime_earned_cents: 1000,
      lifetime_paid_cents: 0,
      last_paid_at: null,
      last_active_at: "2025-06-15T18:00:00Z",
      total_items: 40,
      items_today: 8,
      items_7d: 24,
      items_since_last_paid: 40,
      arena_booked_items: 0,
      extra_items: 40,
      by_surface: [
        { key: "invite_link_pair", label: "Invite-link pairs", count: 8 },
        { key: "label_triage", label: "Card reviews", count: 16 },
        { key: "label_compare", label: "Card comparisons", count: 10 },
        { key: "label_claim", label: "Claim checks", count: 6 },
      ],
      recent_payouts: [],
    },
  ],
};

describe("HelperWorkAndPayouts (#16556)", () => {
  let host: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    (globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;
    mockAccessLevel = "owner";
    mockFetchJSON.mockReset();
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
  });

  afterEach(async () => {
    await act(async () => root.unmount());
    host.remove();
  });

  it("renders one unified owed balance across invite-link pairs and labeling work", async () => {
    await act(async () => {
      root.render(<HelperWorkAndPayouts initialData={SAMPLE_RESPONSE} />);
    });

    expect(host.querySelector('[data-testid="summary-total-owed"]')?.textContent).toBe("$10.00");
    expect(host.querySelector('[data-testid="unified-owed-711"]')?.textContent).toBe("$10.00");
    expect(host.textContent).toContain("Casey Example");
    expect(host.textContent).toContain("Never paid");
    expect(host.textContent).toContain("40 total");
    expect(host.textContent).toContain("8 Invite-link pairs");
    expect(host.textContent).toContain("16 Card reviews");
    expect(host.textContent).toContain("10 Card comparisons");
    expect(host.textContent).toContain("6 Claim checks");
  });

  it("confirms and posts idempotent mark-paid with optional note", async () => {
    mockFetchJSON
      .mockResolvedValueOnce({
        status: "ok",
        paid_cents: 1000,
        idempotent_replay: false,
        helper: { ...SAMPLE_RESPONSE.helpers[0], owed_cents: 0, lifetime_paid_cents: 1000 },
      })
      .mockResolvedValueOnce({
        ...SAMPLE_RESPONSE,
        summary: { ...SAMPLE_RESPONSE.summary, total_owed_cents: 0, total_paid_cents: 1000 },
        helpers: [{ ...SAMPLE_RESPONSE.helpers[0], owed_cents: 0, lifetime_paid_cents: 1000 }],
      });

    await act(async () => {
      root.render(<HelperWorkAndPayouts initialData={SAMPLE_RESPONSE} />);
    });

    await act(async () => {
      (host.querySelector('[data-testid="unified-mark-paid-711"]') as HTMLButtonElement).click();
    });

    const noteInput = host.querySelector('input[aria-label="Payment note for Casey Example"]') as HTMLInputElement;
    await act(async () => {
      Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value")?.set?.call(
        noteInput,
        "Test payout",
      );
      noteInput.dispatchEvent(new Event("input", { bubbles: true }));
    });

    await act(async () => {
      (host.querySelector('[data-testid="unified-confirm-paid-711"]') as HTMLButtonElement).click();
    });

    expect(mockFetchJSON).toHaveBeenCalledWith(
      "/api/admin/helper-payouts/mark-paid",
      "owner-token",
      expect.objectContaining({ method: "POST" }),
    );
    const body = JSON.parse(String(mockFetchJSON.mock.calls[0][2].body));
    expect(body.user_id).toBe(711);
    expect(body.amount_cents).toBe(1000);
    expect(body.note).toBe("Test payout");
    expect(typeof body.idempotency_key).toBe("string");
    expect(host.textContent).toContain("Marked $10.00 paid to Casey Example.");
  });

  it("hides everything for non-owners and uses light-mode design tokens only", async () => {
    mockAccessLevel = "admin";
    await act(async () => {
      root.render(<HelperWorkAndPayouts initialData={SAMPLE_RESPONSE} />);
    });
    expect(host.textContent).toBe("");

    const src = fs.readFileSync(
      path.resolve(__dirname, "../../components/admin/HelperWorkAndPayouts.tsx"),
      "utf8",
    );
    expect(src).not.toMatch(/\bdark:/);
    expect(src).not.toMatch(/bg-slate-|text-white/);
    expect(src).not.toMatch(/#[0-9a-fA-F]{3,8}\b/);
  });
});
