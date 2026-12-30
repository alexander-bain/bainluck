/** @jest-environment jsdom */
/** Access & Invites: one labeled link per person or group, one switch each (#16556). */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { SWRConfig } from "swr";

/** The real one is renewed when the tab comes back into view or back online. */
let mockSecret = "account-token";
jest.mock("@/components/admin/AdminAuthProvider", () => ({
  useAdminAuth: () => ({ secret: mockSecret, mode: "account", accessLevel: "owner", email: null, clearSecret: jest.fn() }),
}));

import InviteLinks from "@/components/admin/InviteLinks";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const URL_BASE = "/api/admin/grader-invites";
const link = (code: string) => `https://www.bainluck.com/grade#invite=${code}`;
const invite = (id: string, label: string, active = true, joined: number | null = null) => ({
  id,
  label,
  link: link(`code-${id}`),
  active,
  created_at: "2025-01-10T20:00:00+00:00",
  joined,
});

/** "lost": the connection dropped. "cut": a 200 whose body stopped half way. `page`: not the app's own answer. */
type Reply = { status?: number; json?: unknown; page?: string } | "lost" | "cut";
type Server = (method: string, path: string, body: Record<string, unknown>) => Reply | Promise<Reply>;

/** What the server holds. A save changes it whether or not its answer gets back. */
let stored: ReturnType<typeof invite>[];
const server = (method: string, path: string, body: Record<string, unknown>): Reply => {
  if (method === "GET") return { json: { invites: stored } };
  if (method === "POST") {
    const made = invite("c", String(body.label).trim().replace(/\s+/g, " "));
    stored = [made, ...stored];
    return { status: 201, json: made };
  }
  const id = path.split("/").pop();
  stored = stored.map((i) => (i.id === id ? { ...i, active: Boolean(body.active) } : i));
  // The real answer to a switch carries no count.
  return { json: { ...stored.find((i) => i.id === id), joined: undefined } };
};

let calls: { method: string; path: string; body: unknown }[] = [];
let respond: Server;
let host: HTMLDivElement;
let root: Root;

const text = () => host.textContent ?? "";
const wait = (ms = 0) => act(async () => void (await jest.advanceTimersByTimeAsync(ms)));
const press = async (el: Element | null | undefined) => {
  if (!el) throw new Error(`Nothing to press. On screen: ${text()}`);
  await act(async () => (el as HTMLElement).click());
  await wait();
};
const row = (label: string) => [...host.querySelectorAll("tbody tr")].find((r) => r.textContent?.includes(label));
const rowFor = (label: string) => row(label)?.textContent;
/** Null whenever the row does not say on or off, also to somebody listening to it. */
const switchFor = (label: string) => row(label)?.querySelector('[role="switch"], [aria-checked]') ?? null;
const isOn = (label: string) => switchFor(label)?.getAttribute("aria-checked");
const button = (words: string) => [...host.querySelectorAll("button")].find((b) => b.textContent === words);
const sent = (method: string) => calls.filter((c) => c.method === method);
const type = async (value: string) => {
  const input = host.querySelector("input") as HTMLInputElement;
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, value);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
};
/** The site's own settings (`components/SWRProvider.tsx`): nothing is read again unless this screen asks. */
const settings = {
  dedupingInterval: 5000,
  revalidateOnFocus: false,
  revalidateOnReconnect: false,
  shouldRetryOnError: false,
  keepPreviousData: true,
};
let cache = new Map();
const show = async (screen: React.ReactNode) => {
  await act(async () => root.render(<SWRConfig value={{ ...settings, provider: () => cache }}>{screen}</SWRConfig>));
  await wait(20);
};
const open = () => show(<InviteLinks />);

beforeEach(() => {
  jest.useFakeTimers();
  calls = [];
  cache = new Map();
  mockSecret = "account-token";
  stored = [invite("b", "Family group chat", true, 6), invite("a", "Mom", true, 1)];
  respond = server;
  global.fetch = jest.fn(async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const method = init.method ?? "GET";
    const path = new URL(String(input)).pathname;
    const body = typeof init.body === "string" ? JSON.parse(init.body) : {};
    calls.push({ method, path, body });
    const reply = await respond(method, path, body);
    if (reply === "lost") throw new TypeError("Failed to fetch");
    const { status = 200, json, page } = reply === "cut" ? { page: '{"id":"a","act' } : reply;
    const words = page ?? JSON.stringify(json);
    return { ok: status < 400, status, json: async () => JSON.parse(words), text: async () => words } as Response;
  }) as typeof fetch;
  host = document.body.appendChild(document.createElement("div"));
  root = createRoot(host);
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  jest.useRealTimers();
});

it("switches one link off with one press, and leaves the others alone", async () => {
  await open();
  await press(switchFor("Mom"));
  expect(calls.slice(1)).toEqual([{ method: "PATCH", path: `${URL_BASE}/a`, body: { active: false } }]);
  expect([isOn("Mom"), isOn("Family group chat")]).toEqual(["false", "true"]);
  expect(switchFor("Mom")?.getAttribute("aria-label")).toBe("Link for Mom");
});

it("says how many joined by each link, and keeps the count when a switch answers without one", async () => {
  await open();
  expect(rowFor("Family group chat")).toContain("Joined: 6");
  await press(switchFor("Mom"));
  expect(isOn("Mom")).toBe("false");
  expect(rowFor("Mom")).toContain("Joined: 1");
});

it("never calls a count it could not read zero", async () => {
  stored = [invite("a", "Mom", true, null)];
  await open();
  expect(text()).toContain("Joined: Not known");
  expect(text()).not.toContain("Joined: 0");
});

/** Every way a save can land without this screen being told so. */
const UNTOLD: [string, Reply][] = [
  ["the connection dropped", "lost"],
  ["the answer was cut off half way", "cut"],
  ["a gateway gave up and sent its own page", { status: 503, page: "<html>Application error</html>" }],
  ["a gateway stopped waiting", { status: 408, page: "Request Timeout" }],
  ["the server lost its own answer and said it was not saved", { status: 503, json: { detail: "The switch was not saved. Try again in a moment." } }],
  ["the answer was about another link", { json: invite("b", "Family group chat") }],
];

describe.each([
  ["on", false],
  ["off", true],
] as const)("switching a link %s", (asked, was) => {
  const old = was ? "on" : "off";
  beforeEach(async () => {
    stored = [invite("b", "Family group chat"), invite("a", "Mom", was)];
    await open();
  });

  it("shows neither on nor off until the server has answered", async () => {
    let answer!: () => void;
    const held = new Promise<void>((go) => (answer = go));
    respond = async (...request) => {
      await held;
      return server(...request);
    };
    await press(switchFor("Mom"));
    expect(switchFor("Mom")).toBeNull();
    expect(rowFor("Mom")).toContain("Saving…");
    expect(isOn("Family group chat")).toBe("true");
    answer();
    await wait();
    expect(isOn("Mom")).toBe(String(!was));
  });

  it.each(UNTOLD)("saved, but %s: neither on nor off until the list is read back", async (_how, answer) => {
    let read!: () => void;
    const held = new Promise<void>((go) => (read = go));
    respond = async (method, path, body) => {
      if (method === "GET") {
        await held;
        return server(method, path, body);
      }
      server(method, path, body);
      return answer;
    };
    await press(switchFor("Mom"));
    expect(switchFor("Mom")).toBeNull();
    expect(rowFor("Mom")).toContain("Checking…");
    expect(text()).not.toMatch(/\bis (still )?(on|off)\b|not saved/);

    read();
    await wait();
    expect(isOn("Mom")).toBe(String(!was));
    expect(text()).not.toMatch(/still|not saved|Checking|Not confirmed/);
    expect([sent("PATCH").length, isOn("Family group chat")]).toEqual([1, "true"]);
  });

  it.each([
    [404, "That link was not found.", "That link was not found."],
    [429, "Too many requests.", "Too many requests."],
    [401, "Invalid token", "Your sign-in was not accepted. Sign in again, then retry."],
  ])("refused before saving (%s): it is where it was, at once, with the reason", async (status, detail, reason) => {
    // A sign-in that is not accepted is not accepted for reading the list either.
    respond = (method, path, body) =>
      method === "PATCH" || status === 401 ? { status, json: { detail } } : server(method, path, body);
    await press(switchFor("Mom"));
    expect(isOn("Mom")).toBe(String(was));
    expect(text()).toContain(`Mom is still ${old}. ${reason}`);
    expect(sent("PATCH")).toHaveLength(1);
  });

  it("refused by a server that could not save: read back first, then the reason", async () => {
    respond = (method, path, body) =>
      method === "PATCH" ? { status: 503, json: { detail: "The switch was not saved. Try again in a moment." } } : server(method, path, body);
    await press(switchFor("Mom"));
    expect(sent("GET")).toHaveLength(2);
    expect(isOn("Mom")).toBe(String(was));
    expect(text()).toContain(`Mom is still ${old}. The switch was not saved. Try again in a moment.`);
  });

  it("never reached the server: says it is still where it was only once nothing can land any more", async () => {
    respond = (method, path, body) => (method === "PATCH" ? "lost" : server(method, path, body));
    await press(switchFor("Mom"));
    await wait(7_500);
    expect(switchFor("Mom")).toBeNull();
    expect(text()).not.toContain("still");
    await wait(2_000);
    expect(isOn("Mom")).toBe(String(was));
    expect(text()).toContain(`Mom is still ${old}. The change was not saved.`);
    expect(sent("PATCH")).toHaveLength(1);
  });

  it("landed after the first look: the old state on that look is not taken for the answer", async () => {
    respond = (method, path, body) => {
      if (method === "GET") return server(method, path, body);
      setTimeout(() => server(method, path, body), 1_000);
      return "lost";
    };
    await press(switchFor("Mom"));
    expect(sent("GET")).toHaveLength(2);
    expect(switchFor("Mom")).toBeNull();
    await wait(2_500);
    expect(isOn("Mom")).toBe(String(!was));
    expect(text()).not.toContain("still");
  });

  it("the list cannot be read either: not confirmed, also after coming back, until a read works", async () => {
    respond = (method, path, body) => {
      if (method !== "GET") server(method, path, body);
      return "lost";
    };
    await press(switchFor("Mom"));
    await wait(9_000);
    const unknown = () => {
      expect(switchFor("Mom")).toBeNull();
      expect(rowFor("Mom")).toContain("Not confirmed");
      expect(text()).toContain("Not confirmed: Mom.");
      expect(text()).not.toMatch(/still|not saved/);
      expect(isOn("Family group chat")).toBe("true");
    };
    unknown();
    await press(button("Check again"));
    unknown();
    await show(<p>Another page</p>);
    await open();
    unknown();

    respond = server;
    await press(button("Check again"));
    expect(isOn("Mom")).toBe(String(!was));
    expect(text()).not.toContain("Not confirmed");
    expect(sent("PATCH")).toHaveLength(1);
  });

  it("leaving before it is known and coming back shows neither on nor off", async () => {
    respond = (method, path, body) => {
      if (method === "GET") return new Promise<Reply>(() => {});
      server(method, path, body);
      return "lost";
    };
    await press(switchFor("Mom"));
    await show(<p>Another page</p>);
    await open();
    expect(switchFor("Mom")).toBeNull();
    expect(isOn("Family group chat")).toBe("true");
  });

  it("a sign-in renewed meanwhile, with the list out of reach, does not bring the old state back", async () => {
    respond = (method, path, body) => {
      if (method !== "GET") server(method, path, body);
      return "lost";
    };
    mockSecret = "renewed-token";
    await open();
    await press(switchFor("Mom"));
    await wait(9_000);
    expect(switchFor("Mom")).toBeNull();
    expect(rowFor("Mom")).toContain("Not confirmed");
  });

  it("a notice goes as soon as the list says otherwise", async () => {
    respond = (method, path, body) => {
      if (method === "PATCH") return { status: 429, json: { detail: "Too many requests." } };
      stored = [invite("b", "Family group chat"), invite("a", "Mom", !was)]; // changed in another tab
      return server(method, path, body);
    };
    await press(switchFor("Mom"));
    expect(isOn("Mom")).toBe(String(!was));
    expect(text()).not.toContain("still");
  });

  it("reading one link back does not undo another that was switched meanwhile", async () => {
    let read!: () => void;
    const held = new Promise<void>((go) => (read = go));
    respond = async (method, path, body) => {
      const reply = server(method, path, body);
      if (method === "GET") await held; // read before the other link was switched, back after it
      return path.endsWith("/a") ? "lost" : reply;
    };
    await press(switchFor("Mom"));
    await press(switchFor("Family group chat"));
    expect(isOn("Family group chat")).toBe("false");
    read();
    await wait();
    expect([isOn("Mom"), isOn("Family group chat")]).toEqual([String(!was), "false"]);
  });
});

describe("making a link", () => {
  const box = () => host.querySelector("input")?.value;
  const makeIt = () => host.querySelector<HTMLButtonElement>('button[type="submit"]');
  const make = async (name: string) => {
    await type(name);
    await press(makeIt());
  };

  it("shows it at once, and shows the server's reason when it will not", async () => {
    await open();
    expect(makeIt()?.disabled).toBe(true);
    await make("Sunday golf");
    expect(calls[1]).toEqual({ method: "POST", path: URL_BASE, body: { label: "Sunday golf" } });
    expect([isOn("Sunday golf"), box()]).toEqual(["true", ""]);

    respond = (method, path, body) =>
      method === "POST" ? { status: 409, json: { detail: "There is already a link called Mom." } } : server(method, path, body);
    await make("mom");
    expect(text()).toContain("There is already a link called Mom.");
    expect(box()).toBe("mom");
  });

  it.each(["lost", "cut"] as const)("made, but the answer was %s: it shows up, and nothing says it failed", async (answer) => {
    await open();
    respond = (method, path, body) => {
      const reply = server(method, path, body);
      return method === "POST" ? answer : reply;
    };
    await make("  Sunday   golf ");
    expect([isOn("Sunday golf"), box()]).toEqual(["true", ""]);
    expect(text()).not.toMatch(/not made|Failed|Not confirmed/);
  });

  it("says it was not made only once the list has been read back, and keeps the name", async () => {
    await open();
    respond = (method, path, body) => (method === "POST" ? "lost" : server(method, path, body));
    await make("Sunday golf");
    await wait(7_500);
    expect(text()).not.toContain("not made");
    expect(makeIt()?.disabled).toBe(true);
    await wait(2_000);
    expect(text()).toContain("The link for Sunday golf was not made. Try again.");
    expect(box()).toBe("Sunday golf");
  });

  it("does not take an older link of that name for the new one", async () => {
    await open();
    respond = (method, path, body) => (method === "POST" ? "lost" : server(method, path, body));
    await make("Mom");
    await wait(9_000);
    expect(text()).toContain("The link for Mom was not made. Try again.");
  });

  it("claims nothing when the list cannot be read back either", async () => {
    await open();
    respond = (method, path, body) => {
      if (method === "POST") server(method, path, body);
      return "lost";
    };
    await make("Sunday golf");
    await wait(9_000);
    expect(text()).toContain("Not confirmed: the link for Sunday golf may have been made.");
    expect(box()).toBe("Sunday golf");
  });

  it("does not pass one new link off as the whole list when the list never loaded", async () => {
    respond = (method, path, body) => (method === "GET" ? { status: 503, json: { detail: "The links could not be read just now." } } : server(method, path, body));
    await open();
    await make("Sunday golf");
    expect(rowFor("Sunday golf")).toBeUndefined();
    expect(text()).toContain("The links could not be loaded.");
    respond = server;
  });
});

it("copies exactly the link the server made, and shows it when it cannot copy", async () => {
  const writeText = jest.fn(async (_text: string) => {});
  Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
  await open();
  const copyMom = () => switchFor("Mom")?.closest("tr")?.querySelector("button");
  await press(copyMom());
  expect(writeText).toHaveBeenCalledWith(link("code-a"));
  expect(copyMom()?.textContent).toBe("Copied");

  writeText.mockRejectedValue(new Error("not allowed"));
  await press(copyMom());
  expect(text()).toContain(link("code-a"));
});

it("never calls a failed read an empty list", async () => {
  respond = () => ({ status: 503, json: { detail: "The links could not be read just now." } });
  await open();
  expect(text()).toContain("The links could not be loaded. The links could not be read just now.");
  expect(text()).not.toContain("No links yet.");
});
