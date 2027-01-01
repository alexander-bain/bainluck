/**
 * @jest-environment jsdom
 */

import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { SWRConfig } from "swr";

import TeamClustersCard, {
  TEAM_CLUSTERS_ALERT_THRESHOLD,
  TEAM_CLUSTERS_HREF,
  TEAM_CLUSTERS_SUMMARY_PATH,
  parseTeamClustersAwaiting,
} from "@/app/grade/label/TeamClustersCard";
import LabelPage from "@/app/grade/label/page";
import { adminFetch, adminFetchJSON } from "@/lib/adminFetch";

const mockSession = {
  mode: "account",
  accessLevel: "owner",
  secret: "made-up-session-token",
  email: "tester@example.com",
  displayName: "Pat",
  clearSecret: jest.fn(),
};

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));
jest.mock("@/components/AuthProvider", () => ({
  useOptionalAuthContext: () => ({ user: { uid: "u-1" } }),
}));
jest.mock("@/components/admin/AdminAuthProvider", () => ({
  __esModule: true,
  default: ({ children }: { children: React.ReactNode }) => children,
  useAdminAuth: () => mockSession,
}));
jest.mock("@/components/admin/FunProgressPanel", () => ({
  __esModule: true,
  default: () => null,
}));
jest.mock("@/lib/discoverInteractions", () => ({
  setDiscoverLearningGate: jest.fn(),
}));
jest.mock("@/lib/adminFetch", () => ({
  ...jest.requireActual("@/lib/adminFetch"),
  adminFetch: jest.fn(),
  adminFetchJSON: jest.fn(),
}));
jest.mock("@/lib/ranking/otherGradingInbox373", () => ({
  OTHER_GRADING_PROBE_TIMEOUT_MS: 2000,
  loadWaitingAdminGradingRows: async () => ({ rows: [], failedCount: 0 }),
}));
jest.mock("@/lib/api", () => ({
  ...jest.requireActual("@/lib/api"),
  fetchEvalsLadderGrades: async () => null,
  fetchEvalsSearch: async () => null,
}));

const readJSON = jest.mocked(adminFetchJSON);
const fetchRaw = jest.mocked(adminFetch);

let host: HTMLElement;
let root: Root;

async function flushMicrotasks(ticks = 6) {
  for (let i = 0; i < ticks; i += 1) {
    await act(async () => {
      await Promise.resolve();
    });
  }
}

beforeAll(() => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  window.scrollTo = jest.fn();
});

beforeEach(() => {
  mockSession.mode = "account";
  mockSession.accessLevel = "owner";
  mockSession.secret = "made-up-session-token";
  readJSON.mockReset();
  fetchRaw.mockReset();
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
});

afterEach(() => {
  act(() => root.unmount());
  host.remove();
});

describe("parseTeamClustersAwaiting", () => {
  it("accepts non-negative integers and rejects malformed payloads", () => {
    expect(parseTeamClustersAwaiting({ awaiting: 0 })).toBe(0);
    expect(parseTeamClustersAwaiting({ awaiting: 14 })).toBe(14);
    expect(parseTeamClustersAwaiting({ awaiting: -1 })).toBeNull();
    expect(parseTeamClustersAwaiting({ awaiting: 2.5 })).toBeNull();
    expect(parseTeamClustersAwaiting({ awaiting: "14" })).toBeNull();
    expect(parseTeamClustersAwaiting({})).toBeNull();
    expect(parseTeamClustersAwaiting(null)).toBeNull();
  });
});

describe("TeamClustersCard", () => {
  it("renders nothing when awaiting is null or zero", async () => {
    await act(async () => root.render(<TeamClustersCard awaiting={null} />));
    expect(host.querySelector('[data-testid="label-inbox-team-clusters-card"]')).toBeNull();

    await act(async () => root.render(<TeamClustersCard awaiting={0} />));
    expect(host.querySelector('[data-testid="label-inbox-team-clusters-card"]')).toBeNull();
  });

  it("renders badge and 1-tap link without alert note below the threshold (invented count 14)", async () => {
    await act(async () => root.render(<TeamClustersCard awaiting={14} />));
    const card = host.querySelector<HTMLAnchorElement>(
      '[data-testid="label-inbox-team-clusters-card"]',
    );
    expect(card).not.toBeNull();
    expect(card?.getAttribute("href")).toBe(TEAM_CLUSTERS_HREF);
    expect(TEAM_CLUSTERS_HREF).toBe("/admin/matching?tab=team-duplicates");
    expect(card?.textContent).toContain("Team duplicates");
    expect(card?.textContent).toContain("14 waiting");
    expect(card?.textContent).toContain("Team pairs waiting for a merge or keep-separate call");
    expect(host.querySelector('[data-testid="label-inbox-team-clusters-alert"]')).toBeNull();
  });

  it("shows exact count-to-clear when at or above threshold (25 fires alert; invented count 28)", async () => {
    expect(TEAM_CLUSTERS_ALERT_THRESHOLD).toBe(25);
    await act(async () => root.render(<TeamClustersCard awaiting={28} />));
    const alert = host.querySelector('[data-testid="label-inbox-team-clusters-alert"]');
    expect(alert?.textContent).toBe(
      "Answer 4 to clear the Admin Health alert (fires at 25 or more).",
    );

    await act(async () => root.render(<TeamClustersCard awaiting={25} />));
    expect(
      host.querySelector('[data-testid="label-inbox-team-clusters-alert"]')?.textContent,
    ).toBe("Answer 1 to clear the Admin Health alert (fires at 25 or more).");
  });
});

describe("UnifiedLabelPage team-cluster integration", () => {
  const emptyBatches = { grader: "user:1", batches: [], inbox_order: [] };
  const sampleBatch = {
    batch_id: "label-triage-daily-sample",
    title: "Harbor check",
    short_label: "Daily",
    question_kind: "daily_triage",
    total_items: 4,
    completed_count: 0,
    example_count: 0,
    surface: "daily_triage",
    record_only: false,
    start_here: true,
  };

  async function mountInbox() {
    await act(async () => {
      root.render(
        <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0 }}>
          <LabelPage />
        </SWRConfig>,
      );
    });
    await flushMicrotasks();
  }

  it.each(["owner", "admin"])(
    "loads summary and renders card for %s (folded into Optional for owner, waiting for admin)",
    async (level) => {
      mockSession.accessLevel = level;
      readJSON.mockImplementation(async (path: string) => {
        if (path === TEAM_CLUSTERS_SUMMARY_PATH) return { awaiting: 28 };
        if (path.includes("search-eval")) return { slate_id: "s-1", total: 0, graded: 0, items: [] };
        if (path.includes("/label/batches")) return emptyBatches;
        return null;
      });

      await mountInbox();

      expect(readJSON).toHaveBeenCalledWith(TEAM_CLUSTERS_SUMMARY_PATH, mockSession.secret);
      const card = host.querySelector<HTMLAnchorElement>(
        '[data-testid="label-inbox-team-clusters-card"]',
      );
      expect(card).not.toBeNull();
      expect(card?.getAttribute("href")).toBe("/admin/matching?tab=team-duplicates");
      expect(card?.textContent).toContain("28 waiting");
      expect(card?.textContent).toContain("Answer 4 to clear the Admin Health alert");
      if (level === "owner") {
        const optional = host.querySelector<HTMLDetailsElement>('[data-testid="label-inbox-optional"]');
        expect(optional?.open).toBe(false);
        expect(optional?.contains(card)).toBe(true);
        expect(host.querySelector('[data-testid="label-inbox-empty"]')?.textContent).toContain("optional");
      } else {
        expect(host.querySelector('[data-testid="label-inbox-waiting"]')?.contains(card)).toBe(true);
        expect(host.querySelector('[data-testid="label-inbox-empty"]')).toBeNull();
      }
    },
  );

  it("never probes or renders the card for a labeler helper", async () => {
    mockSession.accessLevel = "labeler";
    readJSON.mockImplementation(async (path: string) => {
      if (path.includes("/label/batches")) {
        return {
          grader: "user:2",
          batches: [sampleBatch],
          inbox_order: [{ id: sampleBatch.batch_id, place: 1, start_here: true, record_only: false }],
        };
      }
      return null;
    });

    await mountInbox();

    expect(
      readJSON.mock.calls.some(([p]) => String(p).includes("team-clusters")),
    ).toBe(false);
    expect(host.querySelector('[data-testid="label-inbox-team-clusters-card"]')).toBeNull();
    expect(host.textContent).toContain("Harbor check");
  });

  it("fails silently and non-blockingly when the summary endpoint errors", async () => {
    mockSession.accessLevel = "admin";
    readJSON.mockImplementation(async (path: string) => {
      if (path === TEAM_CLUSTERS_SUMMARY_PATH) throw new Error("network down");
      if (path.includes("/label/batches")) {
        return {
          grader: "user:1",
          batches: [sampleBatch],
          inbox_order: [{ id: sampleBatch.batch_id, place: 1, start_here: true, record_only: false }],
        };
      }
      return null;
    });

    await mountInbox();

    expect(host.textContent).toContain("Harbor check");
    expect(host.querySelector('[data-testid="label-inbox-team-clusters-card"]')).toBeNull();
    expect(host.querySelector('[data-testid="label-inbox-probe-error"]')).toBeNull();
    expect(host.querySelector('[role="alert"]')).toBeNull();
  });
});
