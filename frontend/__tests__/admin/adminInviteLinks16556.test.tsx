/** @jest-environment jsdom */
/** Access & Invites: one labeled link per person or group, one switch each (#16556). */
import React, { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { SWRConfig } from "swr";

jest.mock("@/components/admin/AdminAuthProvider", () => ({
  useAdminAuth: () => ({ secret: "account-token", mode: "account", accessLevel: "owner", email: null, clearSecret: jest.fn() }),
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

let calls: { method: string; path: string; body: unknown }[] = [];
let respond: (method: string, path: string, body: Record<string, unknown>) => { status?: number; json: unknown };
let host: HTMLDivElement;
let root: Root;

const text = () => host.textContent ?? "";
const settle = async () => {
  for (let i = 0; i < 4; i += 1) await act(async () => new Promise((r) => setTimeout(r, 0)));
};
const press = async (el: Element | null | undefined) => {
  if (!el) throw new Error(`Nothing to press. On screen: ${text()}`);
  await act(async () => (el as HTMLElement).click());
  await settle();
};
const switchFor = (label: string) => host.querySelector(`[role="switch"][aria-label="Link for ${label}"]`);
const isOn = (label: string) => switchFor(label)?.getAttribute("aria-checked");
const type = async (value: string) => {
  const input = host.querySelector("input") as HTMLInputElement;
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, value);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
};
const open = async () => {
  await act(async () =>
    root.render(
      <SWRConfig value={{ provider: () => new Map(), dedupingInterval: 0, shouldRetryOnError: false }}>
        <InviteLinks />
      </SWRConfig>,
    ),
  );
  await settle();
};

beforeEach(() => {
  calls = [];
  respond = (method, path, body) => {
    if (method === "GET") return { json: { invites: [invite("b", "Family group chat", true, 6), invite("a", "Mom", true, 1)] } };
    if (method === "POST") return { status: 201, json: invite("c", String(body.label)) };
    return { json: { ...invite("a", "Mom"), active: body.active } };
  };
  global.fetch = jest.fn(async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const method = init.method ?? "GET";
    const path = new URL(String(input)).pathname;
    const body = typeof init.body === "string" ? JSON.parse(init.body) : {};
    calls.push({ method, path, body });
    const { status = 200, json } = respond(method, path, body);
    return { ok: status < 400, status, json: async () => json, text: async () => JSON.stringify(json) } as Response;
  }) as typeof fetch;
  host = document.body.appendChild(document.createElement("div"));
  root = createRoot(host);
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
});

it("switches one link off with one press, and leaves the others alone", async () => {
  await open();
  await press(switchFor("Mom"));
  expect(calls.slice(1)).toEqual([{ method: "PATCH", path: `${URL_BASE}/a`, body: { active: false } }]);
  expect([isOn("Mom"), isOn("Family group chat")]).toEqual(["false", "true"]);
});

it("leaves the switch where it was when the server did not save it, and says so", async () => {
  await open();
  const list = respond;
  respond = (method, path, body) =>
    method === "PATCH" ? { status: 503, json: { detail: "The switch was not saved. Try again in a moment." } } : list(method, path, body);
  await press(switchFor("Mom"));
  expect(isOn("Mom")).toBe("true");
  expect(text()).toContain("Mom is still on. The switch was not saved. Try again in a moment.");
});

it("says how many joined by each link, and keeps the count when a switch answers without one", async () => {
  await open();
  const rowOf = (label: string) => switchFor(label)?.closest("tr")?.textContent;
  expect(rowOf("Family group chat")).toContain("Joined: 6");
  await press(switchFor("Mom"));
  expect(isOn("Mom")).toBe("false");
  expect(rowOf("Mom")).toContain("Joined: 1");
});

it("never calls a count it could not read zero", async () => {
  respond = () => ({ json: { invites: [invite("a", "Mom", true, null)] } });
  await open();
  expect(text()).toContain("Joined: Not known");
  expect(text()).not.toContain("Joined: 0");
});

it("makes a named link that shows up at once, and shows the server's reason when it will not", async () => {
  await open();
  const makeIt = () => host.querySelector<HTMLButtonElement>('button[type="submit"]');
  expect(makeIt()?.disabled).toBe(true);
  await type("Sunday golf");
  await press(makeIt());
  expect(calls[1]).toEqual({ method: "POST", path: URL_BASE, body: { label: "Sunday golf" } });
  expect(switchFor("Sunday golf")).not.toBeNull();

  respond = () => ({ status: 409, json: { detail: "There is already a link called Mom." } });
  await type("mom");
  await press(makeIt());
  expect(text()).toContain("There is already a link called Mom.");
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
