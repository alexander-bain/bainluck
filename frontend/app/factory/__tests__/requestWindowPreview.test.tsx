/** @jest-environment jsdom */
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import RequestWindowPreview from "../RequestWindowPreview";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

describe("Factory request window preview", () => {
  let host: HTMLDivElement;
  let root: Root;

  beforeEach(() => {
    host = document.createElement("div");
    document.body.append(host);
    root = createRoot(host);
  });

  afterEach(async () => {
    await act(async () => root.unmount());
    host.remove();
    jest.restoreAllMocks();
  });

  function field() {
    return host.querySelector("textarea")!;
  }

  function previewButton() {
    return host.querySelector("button")!;
  }

  async function type(value: string) {
    await act(async () => {
      field().dispatchEvent(new KeyboardEvent("keydown", { key: "a", bubbles: true }));
      Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")!.set!.call(field(), value);
      field().dispatchEvent(new Event("input", { bubbles: true }));
      field().dispatchEvent(new KeyboardEvent("keyup", { key: "a", bubbles: true }));
    });
  }

  test("typing, choosing a kind and previewing make no request or browser storage write", async () => {
    const fetch = jest.spyOn(globalThis, "fetch");
    const xhr = jest.spyOn(globalThis, "XMLHttpRequest");
    const store = jest.spyOn(Storage.prototype, "setItem");
    const submit = jest.fn();
    host.addEventListener("submit", submit);
    await act(async () => root.render(<RequestWindowPreview />));

    expect(previewButton().disabled).toBe(true);
    const words = "<b>Make the crate numbers easier to read.</b>";
    await type(words);
    const kind = host.querySelectorAll<HTMLInputElement>('input[type="radio"]')[1];
    await act(async () => kind.click());
    await act(async () => previewButton().click());

    const home = host.querySelector('[aria-label="Home crate"]')!;
    const publicCrate = host.querySelector('[aria-label="Public crate"]')!;
    expect(home.textContent).toContain("Copperfinch");
    expect(home.textContent).toContain("Something is wrong");
    expect(home.textContent).toContain(words);
    expect(home.querySelector("b")).toBeNull();
    expect(publicCrate.textContent?.trim()).toMatch(/^Public crateA request from home$/);
    expect(host.querySelector("form")).toBeNull();
    expect(fetch).not.toHaveBeenCalled();
    expect(xhr).not.toHaveBeenCalled();
    expect(store).not.toHaveBeenCalled();
    expect(submit).not.toHaveBeenCalled();
  });

  test("keeps 280 visible characters and clears the draft when the preview is reopened", async () => {
    await act(async () => root.render(<RequestWindowPreview />));
    const character = "🧑‍🔧";
    await type(character.repeat(281));

    expect(field().value).toBe(character.repeat(280));
    expect(host.textContent).toContain("280 of 280 characters");
    await act(async () => root.render(null));
    await act(async () => root.render(<RequestWindowPreview />));
    expect(field().value).toBe("");
    expect(previewButton().disabled).toBe(true);
    expect(host.textContent).toContain("0 of 280 characters");
  });
});
