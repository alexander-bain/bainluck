/** @jest-environment jsdom */
/**
 * #15268, child E3 (Call 259): a choice the account did not get says so, and offers
 * to try again. The real page, the real hooks and the real store run here. Only the
 * network and the sign-in are stand-ins.
 */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";

let pathname = "/discover";
jest.mock("next/navigation", () => ({
  useRouter: () => ({ push: jest.fn() }),
  usePathname: () => pathname,
}));

type Reader = { uid: string; displayName: string; email: string; photoURL: null };
const READER_A: Reader = { uid: "reader-a", displayName: "Jordan", email: "", photoURL: null };
const READER_B: Reader = { uid: "reader-b", displayName: "Robin", email: "", photoURL: null };
let reader: Reader | null = READER_A;
const mockAuth = () => ({
  user: reader,
  isAuthenticated: reader !== null,
  isLoading: false,
  signInWithGoogle: jest.fn(),
  signInWithApple: jest.fn(),
  signOut: jest.fn(),
});
jest.mock("@/components/AuthProvider", () => ({
  useAuthContext: () => mockAuth(),
  useOptionalAuthContext: () => mockAuth(),
}));

jest.mock("@/hooks", () => ({
  usePinnedEvents: jest.requireActual("@/hooks/usePinnedEvents").usePinnedEvents,
  usePinnedFutures: jest.requireActual("@/hooks/usePinnedFutures").usePinnedFutures,
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));
jest.mock("@/components/Analytics/TelemetryPreferences", () => ({ TelemetryPreferences: () => null }));
jest.mock("@/components/discover/SignInToPersonalizeInvite", () => ({
  __esModule: true,
  default: () => null,
}));

const mockApi = {
  addPin: jest.fn(),
  removePin: jest.fn(),
  updateSportAffinities: jest.fn(),
};
jest.mock("@/lib/api", () => ({
  fetchEventsByIdsSettled: jest.fn(async () => ({ items: [], failedIds: [] })),
  fetchFuturesByIdsSettled: jest.fn(async () => ({ items: [], failedIds: [] })),
  fetchUserPins: jest.fn(async () => ({ events: [], futures: [] })),
  fetchUserPreferences: jest.fn(async () => ({
    home_location: null,
    sport_affinities: { nfl: 1.0, tennis: 0.3 },
    onboarding_completed: true,
    favorites: [],
  })),
  removeFavorite: jest.fn(),
  addPin: (...args: unknown[]) => mockApi.addPin(...args),
  removePin: (...args: unknown[]) => mockApi.removePin(...args),
  updateSportAffinities: (...args: unknown[]) => mockApi.updateSportAffinities(...args),
}));

import PreferencesPage from "@/app/preferences/page";
import AccountSaveNotice from "@/components/AccountSaveNotice";
import { usePinnedEvents } from "@/hooks/usePinnedEvents";
import { forgetUnsavedChoices } from "@/lib/accountSaveNotice";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const LINE = "Not saved to your account.";
const refused = () => Promise.reject(new Error("refused"));

/** A page with two cards whose pins can be tapped. */
function Card() {
  const { togglePin, isPinned } = usePinnedEvents();
  return (
    <>
      <button data-testid="pin" aria-pressed={isPinned(12)} onClick={() => togglePin(12)}>
        Pin
      </button>
      <button data-testid="other-pin" aria-pressed={isPinned(34)} onClick={() => togglePin(34)}>
        Pin
      </button>
    </>
  );
}

describe("a choice the account did not get (#15268, child E3)", () => {
  let host: HTMLDivElement;
  let root: Root;
  let page: React.ReactNode;

  const draw = () =>
    act(async () => {
      root.render(
        <>
          {page}
          <AccountSaveNotice />
        </>,
      );
    });
  const open = async (path: string, content: React.ReactNode) => {
    pathname = path;
    page = content;
    await draw();
  };
  const tap = async (button: Element | null | undefined) => {
    expect(button).toBeTruthy();
    await act(async () => {
      (button as HTMLElement).click();
    });
  };
  const button = (label: string, within: ParentNode = host) =>
    Array.from(within.querySelectorAll("button")).find((b) => b.textContent === label);
  const pin = () => host.querySelector('[data-testid="pin"]');
  const interests = () => host.querySelector('[data-testid="preferences-interests-section"]') as HTMLElement;
  const choose = (sport: string, level: string) =>
    tap(button(level, host.querySelector(`[data-testid="interest-desktop-choices-${sport}"]`)!));

  beforeEach(() => {
    window.localStorage.clear();
    jest.spyOn(console, "warn").mockImplementation(() => {});
    reader = READER_A;
    mockApi.addPin.mockReset().mockResolvedValue({});
    mockApi.removePin.mockReset().mockResolvedValue({});
    mockApi.updateSportAffinities.mockReset().mockResolvedValue({});
    host = document.createElement("div");
    document.body.appendChild(host);
    root = createRoot(host);
  });

  afterEach(async () => {
    await act(async () => {
      forgetUnsavedChoices();
      root.unmount();
    });
    host.remove();
    jest.restoreAllMocks();
    jest.useRealTimers();
  });

  it("says so beside Your Interests, and Try again sends the same choice once", async () => {
    mockApi.updateSportAffinities.mockImplementationOnce(refused);
    await open("/preferences", <PreferencesPage />);
    expect(host.textContent).not.toContain(LINE);

    await choose("nfl", "Hide");
    expect(interests().textContent).toContain(LINE);
    // The page has its own line, so the one at the foot of the site stays away.
    expect(host.textContent!.split(LINE)).toHaveLength(2);

    await tap(button("Try again", interests()));
    expect(mockApi.updateSportAffinities.mock.calls).toEqual([
      [{ nfl: -1.0, tennis: 0.3 }],
      [{ nfl: -1.0, tennis: 0.3 }],
    ]);
    expect(host.textContent).not.toContain(LINE);
  });

  it("covers the choices that wait two seconds before they are sent", async () => {
    await open("/preferences", <PreferencesPage />);
    jest.useFakeTimers();
    mockApi.updateSportAffinities.mockImplementationOnce(refused);
    await choose("tennis", "More");
    expect(host.textContent).not.toContain(LINE);
    await act(async () => {
      await jest.advanceTimersByTimeAsync(2000);
    });
    expect(interests().textContent).toContain(LINE);
  });

  it("says so at page level for a pin, and Try again sends the same pin once", async () => {
    mockApi.addPin.mockImplementationOnce(refused);
    await open("/discover", <Card />);
    await tap(pin());
    expect(host.textContent).toContain(LINE);
    expect(pin()!.getAttribute("aria-pressed")).toBe("true");

    let answer: (value: unknown) => void = () => {};
    mockApi.addPin.mockImplementationOnce(() => new Promise((resolve) => (answer = resolve)));
    await tap(button("Try again"));
    await tap(button("Trying…"));
    expect(mockApi.addPin.mock.calls).toEqual([["event", 12], ["event", 12]]);
    await act(async () => answer({}));
    expect(host.textContent).not.toContain(LINE);
  });

  it("shows nothing when the account took the choice", async () => {
    await open("/discover", <Card />);
    await tap(pin());
    await tap(pin());
    expect(mockApi.addPin).toHaveBeenCalledTimes(1);
    expect(mockApi.removePin).toHaveBeenCalledTimes(1);
    expect(host.textContent).not.toContain(LINE);
  });

  it("forgets it when the reader signs out or another account signs in", async () => {
    for (const next of [null, READER_B]) {
      reader = READER_A;
      window.localStorage.clear();
      mockApi.addPin.mockReset().mockImplementation(refused);
      await open("/discover", <Card />);
      await tap(pin());
      expect(host.textContent).toContain(LINE);

      reader = next;
      await draw();
      expect(host.textContent).not.toContain(LINE);
      expect(mockApi.addPin).toHaveBeenCalledTimes(1);
      await act(async () => root.unmount());
      root = createRoot(host);
    }
  });

  it("a slow failure cannot bring back a pin the reader has since taken off", async () => {
    let refuse: (reason: Error) => void = () => {};
    mockApi.addPin.mockImplementationOnce(() => new Promise((_, reject) => (refuse = reject)));
    await open("/discover", <Card />);
    await tap(pin());
    await tap(pin());
    await act(async () => refuse(new Error("late")));
    expect(host.textContent).not.toContain(LINE);
  });

  it("taking a refused pin off again leaves nothing to try again, even while that is on its way", async () => {
    // What the account holds, in the order the requests reach it.
    const received: string[] = [];
    mockApi.addPin.mockImplementation(async () => {
      received.push("add");
      if (received.length === 1) throw new Error("refused");
    });
    let answer: (value: unknown) => void = () => {};
    mockApi.removePin.mockImplementation(() => {
      received.push("remove");
      return new Promise((resolve) => (answer = resolve));
    });
    await open("/discover", <Card />);
    await tap(pin());
    expect(host.textContent).toContain(LINE);

    await tap(pin());
    expect(host.textContent).not.toContain(LINE);
    expect(button("Try again")).toBeUndefined();

    await act(async () => answer({}));
    expect(host.textContent).not.toContain(LINE);
    expect(pin()!.getAttribute("aria-pressed")).toBe("false");
    expect(received).toEqual(["add", "remove"]);
  });

  it("when the changed choice is refused too, Try again sends only the newest one", async () => {
    mockApi.addPin.mockImplementationOnce(refused);
    mockApi.removePin.mockImplementationOnce(refused);
    await open("/discover", <Card />);
    await tap(pin());
    await tap(pin());
    expect(host.textContent).toContain(LINE);

    await tap(button("Try again"));
    expect(mockApi.addPin).toHaveBeenCalledTimes(1);
    expect(mockApi.removePin.mock.calls).toEqual([["event", 12], ["event", 12]]);
    expect(host.textContent).not.toContain(LINE);
    expect(pin()!.getAttribute("aria-pressed")).toBe("false");
  });

  it("changing one refused pin keeps the retry for the other", async () => {
    mockApi.addPin.mockImplementationOnce(refused).mockImplementationOnce(refused);
    await open("/discover", <Card />);
    await tap(pin());
    await tap(host.querySelector('[data-testid="other-pin"]'));
    await tap(pin());
    expect(host.textContent).toContain(LINE);

    await tap(button("Try again"));
    expect(mockApi.addPin.mock.calls).toEqual([["event", 12], ["event", 34], ["event", 34]]);
    expect(mockApi.removePin.mock.calls).toEqual([["event", 12]]);
    expect(host.textContent).not.toContain(LINE);
  });

  it("can be closed", async () => {
    mockApi.addPin.mockImplementation(refused);
    await open("/discover", <Card />);
    await tap(pin());
    await tap(button("Try again"));
    expect(host.textContent).toContain(LINE);
    await tap(host.querySelector('[aria-label="Close"]'));
    expect(host.textContent).not.toContain(LINE);
  });
});
