import { AdminApiError } from "../adminFetch";
import {
  buildSubmissionPayload,
  emptyCuDraft,
  type CuLabelSubmitResponse,
  type CuQueueItem,
  type CuQueueResponse,
  type CuRole,
  type CuScope,
  type CuSplit,
} from "../cuLabeling";
import {
  applyPendingOutboxToQueue,
  clearPendingSubmissionRejection,
  createCuOutboxFlusher,
  extractRetryAfterSeconds,
  formatPendingCountLabel,
  formatSyncCompleteMessage,
  getPendingSubmissionsForRater,
  loadDeviceQueue,
  loadLastSelection,
  loadQueueWithOfflineFallback,
  removeMarketFromQueue,
  removePendingSubmissionByKey,
  saveDeviceQueue,
  saveLastSelection,
  submitOrQueueLabel,
  type StorageLike,
} from "../cuLabelingOffline";

class MemoryStorage implements StorageLike {
  private readonly store = new Map<string, string>();

  getItem(key: string): string | null {
    return this.store.has(key) ? this.store.get(key)! : null;
  }

  setItem(key: string, value: string): void {
    this.store.set(key, value);
  }

  removeItem(key: string): void {
    this.store.delete(key);
  }

  rawDump(): string {
    return JSON.stringify(Object.fromEntries(this.store.entries()));
  }
}

function makeQueueItem(marketId: number, overrides: Partial<CuQueueItem> = {}): CuQueueItem {
  return {
    market_id: marketId,
    title: `Will Market ${marketId} happen?`,
    source: "kalshi",
    category: "politics",
    draw_bucket: "us_politics",
    rules_text: `Rules for market ${marketId}.`,
    linked_start: null,
    resolution_date: "2026-12-01T15:00:00+00:00",
    venue_url: `https://kalshi.com/markets/test-${marketId}`,
    venue_link_label: "Open on Kalshi",
    outcomes: [{ name: "Yes", prob: 0.55 }, { name: "No", prob: 0.45 }],
    outcome_names: ["Yes", "No"],
    subject_candidates: [`Subject ${marketId}`],
    own_label: null,
    practice_feedback: null,
    pair_complete: false,
    peer_labels: [],
    disagreeing_fact_fields: [],
    ...overrides,
  };
}

function makePayload(params: {
  split?: CuSplit;
  role?: CuRole;
  rater?: string;
  marketId: number;
  subject?: string;
}): Record<string, unknown> {
  const draft = emptyCuDraft();
  draft.subjectMode = "candidate";
  draft.selectedCandidates = [params.subject ?? `Subject ${params.marketId}`];
  draft.eventDateMode = "date";
  draft.eventDate = "2026-12-01";
  draft.geography = "us";
  draft.stakes = 3;
  draft.breadth = 3;
  const built = buildSubmissionPayload({
    split: params.split ?? "sealed",
    role: params.role ?? "primary",
    rater: params.rater ?? "Casey",
    marketId: params.marketId,
    draft,
  });
  if (!built.ok) {
    throw new Error(built.error);
  }
  return built.payload;
}

/**
 * Models `POST /api/admin/cu-labeling/label`'s PostgreSQL upsert rule
 * (`uq_cu_fact_labels_split_market_rater_role`: ON CONFLICT DO UPDATE, returns 200).
 */
class FakeCuServer {
  online = true;
  failOnceWithOfflineOnCall: number | null = null;
  authFailure = false;
  postSequence: Array<{ key: string; marketId: number; payload: Record<string, unknown> }> = [];
  postCountsByKey = new Map<string, number>();
  private rowsByKey = new Map<string, Record<string, unknown>>();
  private callCounter = 0;

  constructor(private readonly allItems: Map<CuSplit, CuQueueItem[]>) {}

  async fetchQueue(params: {
    split: CuSplit;
    role: CuRole;
    scope: CuScope;
    rater: string;
  }): Promise<CuQueueResponse> {
    if (!this.online) {
      throw new TypeError("Failed to fetch");
    }
    const items = this.allItems.get(params.split) ?? [];
    const remaining = items.filter((item) => {
      const k = `${params.split}:${item.market_id}:${params.rater.trim().toLowerCase()}:${
        params.split === "practice" ? "primary" : params.role
      }`;
      return !this.rowsByKey.has(k);
    });
    const practiceIds = (this.allItems.get("practice") ?? []).map((m) => m.market_id);
    const practiceDone = practiceIds.filter((id) =>
      this.rowsByKey.has(`practice:${id}:${params.rater.trim().toLowerCase()}:primary`)
    ).length;

    return {
      split: params.split,
      role: params.split === "practice" ? "primary" : params.role,
      scope: params.scope,
      rater: params.rater,
      dataset_file_present: true,
      dataset_file_missing_message: null,
      sealed_locked: params.split === "sealed" && practiceDone < practiceIds.length,
      practice_status: {
        required: practiceIds.length || 5,
        completed: practiceDone,
        unlocked_sealed: practiceIds.length === 0 || practiceDone >= practiceIds.length,
        completed_ids: practiceIds.filter((id) =>
          this.rowsByKey.has(`practice:${id}:${params.rater.trim().toLowerCase()}:primary`)
        ),
        practice_card_ids: practiceIds,
      },
      total_in_scope: items.length,
      completed_by_rater: items.length - remaining.length,
      remaining: remaining.length,
      items: remaining,
    };
  }

  async sendLabel(payload: Record<string, unknown>): Promise<CuLabelSubmitResponse> {
    this.callCounter += 1;
    if (!this.online || this.failOnceWithOfflineOnCall === this.callCounter) {
      throw new TypeError("Failed to fetch");
    }
    if (this.authFailure) {
      throw new AdminApiError(401, "Expired token");
    }
    const split = String(payload.dataset_split) as CuSplit;
    const marketId = Number(payload.market_id);
    const rater = String(payload.rater).trim().toLowerCase();
    const role = String(payload.role) as CuRole;
    const key = `${split}:${marketId}:${rater}:${role}`;

    // Server upsert rule: ON CONFLICT DO UPDATE (accepts repeat POST with 200).
    this.rowsByKey.set(key, payload);
    this.postSequence.push({ key, marketId, payload });
    this.postCountsByKey.set(key, (this.postCountsByKey.get(key) ?? 0) + 1);

    const practiceIds = (this.allItems.get("practice") ?? []).map((m) => m.market_id);
    const practiceDone = practiceIds.filter((id) =>
      this.rowsByKey.has(`practice:${id}:${rater}:primary`)
    ).length;

    return {
      saved: true,
      label: { ...payload, id: this.postSequence.length },
      ...(split === "practice"
        ? {
            practice_feedback: {
              market_id: marketId,
              all_facts_matched: true,
              fields: [
                {
                  field: "subjects",
                  label: "Who or what",
                  matched: true,
                  your_answer: `Subject ${marketId}`,
                  right_answer: `Subject ${marketId}`,
                },
              ],
              typical_stakes: [2, 3],
              typical_breadth: [2, 4],
              explanation: `Server answer key for practice ${marketId}.`,
            },
            practice_status: {
              required: practiceIds.length,
              completed: practiceDone,
              unlocked_sealed: practiceDone >= practiceIds.length,
              completed_ids: practiceIds.filter((id) =>
                this.rowsByKey.has(`practice:${id}:${rater}:primary`)
              ),
              practice_card_ids: practiceIds,
            },
          }
        : {}),
    };
  }
}

describe("cuLabelingOffline", () => {
  it("saves while offline, moves to the next card, and counts waiting answers without leaking sealed data", async () => {
    const storage = new MemoryStorage();
    const sealedCards = [
      makeQueueItem(101, {
        pair_complete: true,
        peer_labels: [
          {
            rater: "Other Labeler",
            role: "primary",
            subjects_answer: { selection_kind: "candidate", selected: ["Secret Peer Answer"] },
            event_date_answer: "2026-12-01",
            no_single_day: false,
            geography_answer: "us",
          },
        ],
        disagreeing_fact_fields: ["subjects"],
      }),
      makeQueueItem(102),
      makeQueueItem(103),
    ];
    const practiceCards = [makeQueueItem(1)];
    const server = new FakeCuServer(
      new Map<CuSplit, CuQueueItem[]>([
        ["sealed", sealedCards],
        ["practice", practiceCards],
      ])
    );

    // Practice done online first so Sealed is unlocked.
    await server.sendLabel(makePayload({ split: "practice", marketId: 1 }));
    server.postSequence = [];
    server.postCountsByKey.clear();

    // Labeler opens Sealed while online: device keeps remaining cards, stripped of peer answers.
    const initialLoad = await loadQueueWithOfflineFallback({
      rater: "Casey",
      split: "sealed",
      role: "primary",
      scope: "shared_100",
      isOnline: true,
      storage,
      fetchQueue: () =>
        server.fetchQueue({ split: "sealed", role: "primary", scope: "shared_100", rater: "Casey" }),
    });
    expect(initialLoad.offline).toBe(false);
    expect(initialLoad.queue?.items.map((i) => i.market_id)).toEqual([101, 102, 103]);
    expect(storage.rawDump()).not.toContain("Secret Peer Answer");
    expect(storage.rawDump()).not.toContain("Other Labeler");

    // Connection drops mid-flight while submitting card 101.
    server.online = false;
    const flusher = createCuOutboxFlusher({
      storage,
      isOnline: () => server.online,
      sendLabel: (p) => server.sendLabel(p),
    });

    const saveRes = await submitOrQueueLabel({
      split: "sealed",
      role: "primary",
      rater: "Casey",
      marketId: 101,
      title: "Will Market 101 happen?",
      payload: makePayload({ split: "sealed", marketId: 101 }),
      storage,
      isOnline: true, // navigator thinks online, but fetch throws TypeError("Failed to fetch")
      flusher,
      sendLabel: (p) => server.sendLabel(p),
    });

    expect(saveRes.outcome).toBe("queued_offline");
    expect(server.postSequence).toHaveLength(0);
    expect(formatPendingCountLabel(getPendingSubmissionsForRater("Casey", storage).length)).toBe(
      "1 answer waiting to send"
    );

    // Page advances to card 102 without needing another server read.
    const nextQueue = removeMarketFromQueue(initialLoad.queue!, 101, {
      incrementCompletedOnServer: false,
    });
    saveDeviceQueue(nextQueue, storage);
    expect(nextQueue.items.map((i) => i.market_id)).toEqual([102, 103]);
  });

  it("survives reload while offline with waiting answers and keeps practicing sealed rules honest", async () => {
    const storage = new MemoryStorage();
    const sealedCards = [makeQueueItem(201), makeQueueItem(202), makeQueueItem(203)];
    const practiceCards = [makeQueueItem(10), makeQueueItem(11)];
    const server = new FakeCuServer(
      new Map<CuSplit, CuQueueItem[]>([
        ["sealed", sealedCards],
        ["practice", practiceCards],
      ])
    );

    // Load practice online first (server unreachable during sealed check later).
    const practiceOnline = await loadQueueWithOfflineFallback({
      rater: "Sam",
      split: "practice",
      role: "primary",
      scope: "shared_100",
      isOnline: true,
      storage,
      fetchQueue: () =>
        server.fetchQueue({ split: "practice", role: "primary", scope: "shared_100", rater: "Sam" }),
    });
    expect(practiceOnline.queue?.items.map((m) => m.market_id)).toEqual([10, 11]);

    // Go offline, finish practice card 10 offline: right answers must NOT be shown locally!
    server.online = false;
    const practiceOfflineSave = await submitOrQueueLabel({
      split: "practice",
      role: "primary",
      rater: "Sam",
      marketId: 10,
      title: "Practice 10",
      payload: makePayload({ split: "practice", rater: "Sam", marketId: 10 }),
      storage,
      isOnline: false,
      sendLabel: (p) => server.sendLabel(p),
    });
    expect(practiceOfflineSave.outcome).toBe("queued_offline");
    expect("response" in practiceOfflineSave).toBe(false);

    // Now test full browser reload offline on Sealed set after loading it earlier while online.
    server.online = true;
    await server.sendLabel(makePayload({ split: "practice", rater: "Casey", marketId: 10 }));
    await server.sendLabel(makePayload({ split: "practice", rater: "Casey", marketId: 11 }));
    saveLastSelection({ rater: "Casey", split: "sealed", role: "primary", scope: "shared_100" }, storage);

    await loadQueueWithOfflineFallback({
      rater: "Casey",
      split: "sealed",
      role: "primary",
      scope: "shared_100",
      isOnline: true,
      storage,
      fetchQueue: () =>
        server.fetchQueue({ split: "sealed", role: "primary", scope: "shared_100", rater: "Casey" }),
    });

    // Drop offline and save card 201.
    server.online = false;
    await submitOrQueueLabel({
      split: "sealed",
      role: "primary",
      rater: "Casey",
      marketId: 201,
      title: "Card 201",
      payload: makePayload({ split: "sealed", rater: "Casey", marketId: 201 }),
      storage,
      isOnline: false,
      sendLabel: (p) => server.sendLabel(p),
    });

    // Browser reloads while still offline (`fetchQueue` rejects, `isOnline: false`):
    const restoredSelection = loadLastSelection("Casey", storage);
    expect(restoredSelection).toEqual({
      split: "sealed",
      role: "primary",
      scope: "shared_100",
    });
    const reloaded = await loadQueueWithOfflineFallback({
      rater: "Casey",
      split: restoredSelection!.split,
      role: restoredSelection!.role,
      scope: restoredSelection!.scope,
      isOnline: false,
      storage,
      fetchQueue: () =>
        server.fetchQueue({ split: "sealed", role: "primary", scope: "shared_100", rater: "Casey" }),
    });

    expect(reloaded.offline).toBe(true);
    expect(reloaded.fromDeviceCache).toBe(true);
    expect(reloaded.queue?.items.map((m) => m.market_id)).toEqual([202, 203]);
    expect(getPendingSubmissionsForRater("Casey", storage)).toHaveLength(1);

    // Labeler fills and saves card 202 too while still offline after reload.
    await submitOrQueueLabel({
      split: "sealed",
      role: "primary",
      rater: "Casey",
      marketId: 202,
      title: "Card 202",
      payload: makePayload({ split: "sealed", rater: "Casey", marketId: 202 }),
      storage,
      isOnline: false,
      sendLabel: (p) => server.sendLabel(p),
    });
    const filteredAfterSecond = applyPendingOutboxToQueue(
      reloaded.queue!,
      getPendingSubmissionsForRater("Casey", storage)
    );
    expect(filteredAfterSecond.items.map((m) => m.market_id)).toEqual([203]);
    expect(formatPendingCountLabel(getPendingSubmissionsForRater("Casey", storage).length)).toBe(
      "2 answers waiting to send"
    );
  });

  it("reconnects and sends waiting answers in FIFO order, survives partial failures, and unlocks practice feedback from server", async () => {
    const storage = new MemoryStorage();
    const server = new FakeCuServer(
      new Map<CuSplit, CuQueueItem[]>([
        ["practice", [makeQueueItem(1), makeQueueItem(2)]],
        ["sealed", [makeQueueItem(301), makeQueueItem(302), makeQueueItem(303)]],
      ])
    );
    const flusher = createCuOutboxFlusher({
      storage,
      isOnline: () => server.online,
      sendLabel: (p) => server.sendLabel(p),
    });

    // Save two practice cards offline -> no answers revealed while offline.
    server.online = false;
    await submitOrQueueLabel({
      split: "practice",
      role: "primary",
      rater: "Jordan",
      marketId: 1,
      title: "P1",
      payload: makePayload({ split: "practice", rater: "Jordan", marketId: 1 }),
      storage,
      isOnline: false,
      flusher,
      sendLabel: (p) => server.sendLabel(p),
    });
    await submitOrQueueLabel({
      split: "practice",
      role: "primary",
      rater: "Jordan",
      marketId: 2,
      title: "P2",
      payload: makePayload({ split: "practice", rater: "Jordan", marketId: 2 }),
      storage,
      isOnline: false,
      flusher,
      sendLabel: (p) => server.sendLabel(p),
    });

    // Reconnects briefly: card 1 sends, card 2 drops mid-flight on HTTP/network failure.
    server.online = true;
    server.failOnceWithOfflineOnCall = 2;
    const partial = await flusher.flush({ rater: "Jordan" });
    expect(partial.sentCount).toBe(1);
    expect(partial.sentMarketIds).toEqual([1]);
    expect(partial.remainingCount).toBe(1);
    expect(partial.stoppedReason).toBe("offline");
    expect(getPendingSubmissionsForRater("Jordan", storage).map((x) => x.marketId)).toEqual([2]);

    // Reconnects again: only card 2 is sent (card 1 is NOT re-sent!).
    server.failOnceWithOfflineOnCall = null;
    const finalFlush = await flusher.flush({ rater: "Jordan" });
    expect(finalFlush.sentCount).toBe(1);
    expect(finalFlush.sentMarketIds).toEqual([2]);
    expect(finalFlush.remainingCount).toBe(0);
    expect(finalFlush.stoppedReason).toBe("completed");
    expect(finalFlush.latestPracticeStatus?.unlocked_sealed).toBe(true);
    expect(finalFlush.latestPracticeFeedback?.explanation).toBe(
      "Server answer key for practice 2."
    );
    expect(formatSyncCompleteMessage(2)).toBe("All waiting answers are in (2 sent to the server).");
    expect(server.postSequence.map((s) => s.marketId)).toEqual([1, 2]);
    expect(server.postCountsByKey.get("practice:1:jordan:primary")).toBe(1);
    expect(server.postCountsByKey.get("practice:2:jordan:primary")).toBe(1);
  });

  it("never sends an answer twice even under concurrent flushes, repeats, or server upserts", async () => {
    const storage = new MemoryStorage();
    const server = new FakeCuServer(
      new Map<CuSplit, CuQueueItem[]>([
        ["practice", [makeQueueItem(1)]],
        ["sealed", [makeQueueItem(401), makeQueueItem(402)]],
      ])
    );
    await server.sendLabel(makePayload({ split: "practice", rater: "Casey", marketId: 1 }));
    server.postSequence = [];
    server.postCountsByKey.clear();

    const flusher = createCuOutboxFlusher({
      storage,
      isOnline: () => server.online,
      sendLabel: (p) => server.sendLabel(p),
    });

    // Offline: enqueue card 401 twice (e.g. double submit) + card 402 once.
    server.online = false;
    const p401 = makePayload({ split: "sealed", rater: "Casey", marketId: 401 });
    const p402 = makePayload({ split: "sealed", rater: "Casey", marketId: 402 });

    await submitOrQueueLabel({
      split: "sealed",
      role: "primary",
      rater: "Casey",
      marketId: 401,
      title: "Card 401",
      payload: p401,
      storage,
      isOnline: false,
      flusher,
      sendLabel: (p) => server.sendLabel(p),
    });
    await submitOrQueueLabel({
      split: "sealed",
      role: "primary",
      rater: "Casey",
      marketId: 401,
      title: "Card 401",
      payload: p401,
      storage,
      isOnline: false,
      flusher,
      sendLabel: (p) => server.sendLabel(p),
    });
    await submitOrQueueLabel({
      split: "sealed",
      role: "primary",
      rater: "Casey",
      marketId: 402,
      title: "Card 402",
      payload: p402,
      storage,
      isOnline: false,
      flusher,
      sendLabel: (p) => server.sendLabel(p),
    });
    expect(getPendingSubmissionsForRater("Casey", storage)).toHaveLength(2);

    // Reconnect and fire two concurrent flushes (e.g. window "online" + mount effect).
    server.online = true;
    const [r1, r2] = await Promise.all([
      flusher.flush({ rater: "Casey" }),
      flusher.flush({ rater: "Casey" }),
    ]);
    expect(r1).toEqual(r2);
    expect(r1.sentMarketIds).toEqual([401, 402]);
    expect(server.postSequence.map((x) => x.marketId)).toEqual([401, 402]);
    expect(server.postCountsByKey.get("sealed:401:casey:primary")).toBe(1);
    expect(server.postCountsByKey.get("sealed:402:casey:primary")).toBe(1);

    // Repeating an already-confirmed submission (offline or online) sends 0 additional POSTs.
    const dupOnline = await submitOrQueueLabel({
      split: "sealed",
      role: "primary",
      rater: "Casey",
      marketId: 401,
      title: "Card 401",
      payload: p401,
      storage,
      isOnline: true,
      flusher,
      sendLabel: (p) => server.sendLabel(p),
    });
    expect(dupOnline.outcome).toBe("duplicate_ignored");

    const dupOffline = await submitOrQueueLabel({
      split: "sealed",
      role: "primary",
      rater: "Casey",
      marketId: 401,
      title: "Card 401",
      payload: p401,
      storage,
      isOnline: false,
      flusher,
      sendLabel: (p) => server.sendLabel(p),
    });
    expect(dupOffline.outcome).toBe("duplicate_ignored");
    await flusher.flush({ rater: "Casey" });

    expect(server.postCountsByKey.get("sealed:401:casey:primary")).toBe(1);
    expect(server.postCountsByKey.get("sealed:402:casey:primary")).toBe(1);
  });

  it("refuses to store tiebreak queues on device and preserves outbox on auth error", async () => {
    const storage = new MemoryStorage();
    const tiebreakQueue: CuQueueResponse = {
      split: "sealed",
      role: "tiebreak",
      scope: "shared_100",
      rater: "Casey",
      dataset_file_present: true,
      dataset_file_missing_message: null,
      sealed_locked: false,
      practice_status: {
        required: 5,
        completed: 5,
        unlocked_sealed: true,
        completed_ids: [1, 2, 3, 4, 5],
        practice_card_ids: [1, 2, 3, 4, 5],
      },
      total_in_scope: 1,
      completed_by_rater: 0,
      remaining: 1,
      items: [makeQueueItem(999)],
    };
    saveDeviceQueue(tiebreakQueue, storage);
    expect(
      loadDeviceQueue({ rater: "Casey", split: "sealed", role: "tiebreak", scope: "shared_100" }, storage)
    ).toBeNull();

    // Auth 401 during flush keeps waiting submission safe on disk.
    const server = new FakeCuServer(new Map([["sealed", [makeQueueItem(501)]]]));
    await submitOrQueueLabel({
      split: "sealed",
      role: "primary",
      rater: "Casey",
      marketId: 501,
      title: "Card 501",
      payload: makePayload({ split: "sealed", rater: "Casey", marketId: 501 }),
      storage,
      isOnline: false,
      sendLabel: (p) => server.sendLabel(p),
    });
    server.online = true;
    server.authFailure = true;
    const flusher = createCuOutboxFlusher({
      storage,
      isOnline: () => server.online,
      sendLabel: (p) => server.sendLabel(p),
    });
    const authRes = await flusher.flush({ rater: "Casey" });
    expect(authRes.stoppedReason).toBe("auth_required");
    expect(authRes.remainingCount).toBe(1);
    expect(getPendingSubmissionsForRater("Casey", storage)).toHaveLength(1);
  });

  it("refuses to report saved when device storage throws while offline", async () => {
    class BrokenStorage extends MemoryStorage {
      setItem(): void {
        throw new Error("QuotaExceededError");
      }
    }
    const res = await submitOrQueueLabel({
      split: "sealed",
      role: "helper",
      rater: "Casey",
      marketId: 601,
      title: "Card 601",
      payload: makePayload({ split: "sealed", rater: "Casey", marketId: 601 }),
      storage: new BrokenStorage(),
      isOnline: false,
      sendLabel: async () => ({ saved: true, label: {} }),
    });
    expect(res.outcome).toBe("storage_refused");
  });

  it("queues 429 rate-limit responses with retry_after and also queues 502/503/504 without dropping", async () => {
    const storage = new MemoryStorage();
    const err429 = new AdminApiError(
      429,
      JSON.stringify({ detail: "Rate limit exceeded: 60/minute", retry_after: 4 })
    );
    expect(extractRetryAfterSeconds(err429)).toBe(4);

    const res429 = await submitOrQueueLabel({
      split: "sealed",
      role: "helper",
      rater: "Helper One",
      marketId: 700,
      title: "Card 700",
      payload: makePayload({ split: "sealed", rater: "Helper One", marketId: 700, role: "helper" }),
      storage,
      isOnline: true,
      sendLabel: async () => {
        throw err429;
      },
    });
    expect(res429.outcome).toBe("queued_offline");
    if (res429.outcome === "queued_offline") {
      expect(res429.rateLimited).toBe(true);
      expect(res429.retryAfterSeconds).toBe(4);
    }

    for (const status of [502, 503, 504]) {
      const marketId = 700 + status;
      const transientRes = await submitOrQueueLabel({
        split: "sealed",
        role: "helper",
        rater: "Helper One",
        marketId,
        title: `Card ${marketId}`,
        payload: makePayload({ split: "sealed", rater: "Helper One", marketId, role: "helper" }),
        storage,
        isOnline: true,
        sendLabel: async () => {
          throw new AdminApiError(status, `HTTP ${status}`);
        },
      });
      expect(transientRes.outcome).toBe("queued_offline");
    }

    // Flush hits 429 once -> pauses as rate_limited without rejecting card 700, then succeeds on retry!
    let calls = 0;
    const sentIds: number[] = [];
    const flusher = createCuOutboxFlusher({
      storage,
      isOnline: () => true,
      sendLabel: async (payload) => {
        calls += 1;
        if (calls === 1) throw err429;
        sentIds.push(Number(payload.market_id));
        return { saved: true, label: { market_id: Number(payload.market_id) } };
      },
    });
    const firstPass = await flusher.flush({ rater: "Helper One" });
    expect(firstPass.stoppedReason).toBe("rate_limited");
    expect(firstPass.retryAfterSeconds).toBe(4);
    expect(firstPass.rejectedItems).toHaveLength(0);

    const secondPass = await flusher.flush({ rater: "Helper One" });
    expect(secondPass.stoppedReason).toBe("completed");
    expect(sentIds).toEqual([700, 1202, 1203, 1204]);
    expect(getPendingSubmissionsForRater("Helper One", storage)).toHaveLength(0);
  });

  it("does not let one permanently refused waiting answer block later queued cards", async () => {
    const storage = new MemoryStorage();
    for (const id of [801, 802, 803]) {
      await submitOrQueueLabel({
        split: "sealed",
        role: "helper",
        rater: "Casey",
        marketId: id,
        title: `Card ${id}`,
        payload: makePayload({ split: "sealed", rater: "Casey", marketId: id, role: "helper" }),
        storage,
        isOnline: false,
        sendLabel: async () => ({ saved: true, label: {} }),
      });
    }
    const flusher = createCuOutboxFlusher({
      storage,
      isOnline: () => true,
      sendLabel: async (payload) => {
        if (payload.market_id === 801) {
          throw new AdminApiError(422, "Invalid geography_answer");
        }
        return { saved: true, label: { market_id: Number(payload.market_id) } };
      },
    });
    const res = await flusher.flush({ rater: "Casey" });
    expect(res.stoppedReason).toBe("completed");
    expect(res.sentMarketIds).toEqual([802, 803]);
    expect(res.rejectedItems).toHaveLength(1);
    expect(res.rejectedItems[0].marketId).toBe(801);

    const key801 = res.rejectedItems[0].key;
    clearPendingSubmissionRejection(key801, storage);
    removePendingSubmissionByKey(key801, storage);
    expect(getPendingSubmissionsForRater("Casey", storage)).toHaveLength(0);
  });

  it("increments own_revision_summary.total_finished alongside completed_by_rater on save", () => {
    const baseQueue: CuQueueResponse = {
      split: "sealed",
      role: "helper",
      scope: "shared_100",
      rater: "Helper One",
      dataset_file_present: true,
      dataset_file_missing_message: null,
      sealed_locked: false,
      practice_status: {
        required: 10,
        completed: 10,
        correct: 9,
        unlocked_sealed: true,
        completed_ids: [],
        practice_card_ids: [],
      },
      own_revision_summary: {
        total_finished: 1,
        flagged_unsure_count: 0,
        cards_revised: 0,
        answers_changed: 0,
      },
      total_in_scope: 100,
      completed_by_rater: 1,
      remaining: 2,
      items: [makeQueueItem(901), makeQueueItem(902)],
    };

    const next = removeMarketFromQueue(baseQueue, 901, { incrementCompletedOnServer: true });
    expect(next.completed_by_rater).toBe(2);
    expect(next.own_revision_summary?.total_finished).toBe(2);
    expect(next.remaining).toBe(1);
  });
});
