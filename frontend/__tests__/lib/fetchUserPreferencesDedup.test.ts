/**
 * L2-205 Item 2 — `GET /api/me/preferences` in-flight coalescing.
 *
 * L2-204 mounted `usePreferredSportProperty` app-wide (via `PinSyncEffect`),
 * which reads `useCategoryInterests` -> `fetchUserPreferences()`. On `/sports`
 * and `/preferences` the route ALSO mounts its own `useCategoryInterests`, so a
 * single hard authenticated load fired TWO identical `GET /api/me/preferences`
 * requests. `fetchUserPreferences` now coalesces concurrent same-identity
 * requests into one network call, keyed by auth token and cleared on settle.
 *
 * These are the invariants from the queue's Item 2 acceptance:
 *  - concurrent consumers on one load => at most one preferences fetch
 *  - cache is not persisted across loads (fresh request after settle)
 *  - a user switch never reuses the prior user's in-flight promise (no leak)
 *
 * Driven directly against a fake `global.fetch` + the registered auth-token
 * getter (no jsdom in this repo).
 */
export {}; // module scope

const ORIGINAL_FETCH = global.fetch;

type ApiModule = typeof import("@/lib/api");

/** Load a FRESH copy of lib/api so the module-level in-flight cache is reset. */
function loadApi(): ApiModule {
  let mod: ApiModule | undefined;
  jest.isolateModules(() => {
    mod = require("@/lib/api") as ApiModule;
  });
  return mod as ApiModule;
}

function jsonResponse(body: unknown): Response {
  return {
    ok: true,
    status: 200,
    json: async () => body,
  } as unknown as Response;
}

/** Flush pending microtasks + timers so async awaits settle. */
const flush = () => new Promise((r) => setTimeout(r, 0));

afterEach(() => {
  global.fetch = ORIGINAL_FETCH;
  jest.clearAllMocks();
});

describe("fetchUserPreferences in-flight coalescing (L2-205 Item 2)", () => {
  it("coalesces concurrent same-identity requests into one network call", async () => {
    const api = loadApi();
    api.setAuthTokenGetter(async () => "token-A");

    let resolveFetch!: (r: Response) => void;
    const pending = new Promise<Response>((r) => {
      resolveFetch = r;
    });
    const fetchMock = jest.fn(() => pending);
    global.fetch = fetchMock as unknown as typeof fetch;

    // Two concurrent consumers (route page + app-shell property) on one load.
    const p1 = api.fetchUserPreferences();
    const p2 = api.fetchUserPreferences();

    await flush(); // let both resolve token + coalesce onto one request

    expect(fetchMock).toHaveBeenCalledTimes(1);

    resolveFetch(jsonResponse({ sport_affinities: { basketball_nba: 1 } }));
    const [r1, r2] = await Promise.all([p1, p2]);

    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(r1).toBe(r2); // identical shared result
  });

  it("does not persist across loads: a fresh call after settle re-fetches", async () => {
    const api = loadApi();
    api.setAuthTokenGetter(async () => "token-A");
    const fetchMock = jest.fn(async () =>
      jsonResponse({ sport_affinities: {} }),
    );
    global.fetch = fetchMock as unknown as typeof fetch;

    await api.fetchUserPreferences(); // settles -> in-flight cleared
    await api.fetchUserPreferences(); // new load -> fresh request

    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("a user switch never reuses the prior user's in-flight promise", async () => {
    const api = loadApi();

    let resolveA!: (r: Response) => void;
    const pendingA = new Promise<Response>((r) => {
      resolveA = r;
    });
    const fetchMock = jest
      .fn()
      .mockImplementationOnce(() => pendingA) // user A (kept in-flight)
      .mockImplementationOnce(async () =>
        jsonResponse({ sport_affinities: { team_b: 1 } }),
      ); // user B
    global.fetch = fetchMock as unknown as typeof fetch;

    api.setAuthTokenGetter(async () => "token-A");
    const pA = api.fetchUserPreferences();
    await flush();

    // Switch identity while A's request is still in-flight.
    api.setAuthTokenGetter(async () => "token-B");
    const pB = api.fetchUserPreferences();
    await flush();

    // B must have issued its own request, not ridden A's in-flight promise.
    expect(fetchMock).toHaveBeenCalledTimes(2);

    resolveA(jsonResponse({ sport_affinities: { team_a_leak: 1 } }));
    const [rA, rB] = await Promise.all([pA, pB]);

    expect(rB).toEqual({ sport_affinities: { team_b: 1 } }); // B's own data
    expect(rA).toEqual({ sport_affinities: { team_a_leak: 1 } }); // A unaffected
  });

  it("a read that began before a save is not handed to a page that opens after it (#16633)", async () => {
    const api = loadApi();
    api.setAuthTokenGetter(async () => "token-A");
    let answerOldRead!: (r: Response) => void;
    global.fetch = jest
      .fn()
      .mockImplementationOnce(() => new Promise<Response>((r) => { answerOldRead = r; }))
      .mockImplementationOnce(async () => jsonResponse({ status: "ok" })) // the save
      .mockImplementationOnce(async () => jsonResponse({ sport_affinities: { hockey: 1 } }));

    const oldRead = api.fetchUserPreferences();
    await flush();
    await api.updateSportAffinities({ hockey: 1 });

    expect(await api.fetchUserPreferences()).toEqual({ sport_affinities: { hockey: 1 } });
    answerOldRead(jsonResponse({ sport_affinities: {} }));
    await oldRead;
  });

  it("a read asked for during a save goes out when the save has landed (#16633)", async () => {
    const api = loadApi();
    api.setAuthTokenGetter(async () => "token-A");
    let land!: (r: Response) => void;
    const fetchMock = jest
      .fn()
      .mockImplementationOnce(() => new Promise<Response>((r) => { land = r; })) // the save
      .mockImplementationOnce(async () => jsonResponse({ sport_affinities: { hockey: 1 } }));
    global.fetch = fetchMock as unknown as typeof fetch;

    const save = api.updateSportAffinities({ hockey: 1 });
    const read = api.fetchUserPreferences();
    await flush();
    expect(fetchMock).toHaveBeenCalledTimes(1);

    land(jsonResponse({ status: "ok" }));
    await save;
    expect(await read).toEqual({ sport_affinities: { hockey: 1 } });
  });

  it.each([
    ["is refused", 0, async () => { throw new Error("no connection"); }],
    ["never comes back", 10_000, () => new Promise<Response>(() => {})],
  ])("a save that %s holds a read for %d ms, not for ever", async (_how, wait, save) => {
    jest.useFakeTimers();
    try {
      const api = loadApi();
      api.setAuthTokenGetter(async () => "token-A");
      const fetchMock = jest
        .fn()
        .mockImplementationOnce(save)
        .mockImplementation(async () => jsonResponse({ sport_affinities: {} }));
      global.fetch = fetchMock as unknown as typeof fetch;

      void api.updateSportAffinities({ hockey: 1 }).catch(() => undefined);
      const read = api.fetchUserPreferences();
      if (wait > 0) {
        await jest.advanceTimersByTimeAsync(wait - 1);
        expect(fetchMock).toHaveBeenCalledTimes(1);
      }
      await jest.advanceTimersByTimeAsync(1);
      expect(await read).toEqual({ sport_affinities: {} });
    } finally {
      jest.useRealTimers();
    }
  });

  it("saves land in the order of the taps, each for the account that was signed in at its tap (#16633, #1496)", async () => {
    const api = loadApi();
    const sent: { who: string; levels: unknown; land: () => void }[] = [];
    global.fetch = jest.fn(
      (_url: string, init: { headers: Record<string, string>; body: string }) =>
        new Promise<Response>((r) =>
          sent.push({
            who: init.headers.Authorization,
            levels: JSON.parse(init.body).sport_affinities,
            land: () => r(jsonResponse({ status: "ok" })),
          }),
        ),
    ) as unknown as typeof fetch;

    api.setAuthTokenGetter(async () => "token-A");
    const first = api.updateSportAffinities({ hockey: 1 });
    const second = api.updateSportAffinities({ hockey: 1, golf: -1 });
    api.setAuthTokenGetter(async () => "token-B");
    await flush();
    expect(sent).toHaveLength(1);

    sent[0].land();
    await first;
    await flush();
    sent[1].land();
    await second;
    expect(sent.map(({ who, levels }) => [who, levels])).toEqual([
      ["Bearer token-A", { hockey: 1 }],
      ["Bearer token-A", { hockey: 1, golf: -1 }],
    ]);
  });

  it("nothing is saved for another account when nobody was signed in at the tap", async () => {
    const api = loadApi();
    global.fetch = jest.fn() as unknown as typeof fetch;
    api.setAuthTokenGetter(async () => null);
    const save = api.updateSportAffinities({ hockey: 1 });
    api.setAuthTokenGetter(async () => "token-B");

    await expect(save).rejects.toThrow("Authentication required");
    expect(global.fetch).not.toHaveBeenCalled();
  });
});
