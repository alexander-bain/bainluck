import { renderToStaticMarkup } from "react-dom/server";
import useSWR from "swr";
import PreviewAuthorityLamp, { readPreviewLamp } from "../PreviewAuthorityLamp";
import fixture from "./fixtures/preview-health.json";

jest.mock("swr");

const url = "https://api.bainluck.com/api/health";
const yesterday = "2025-10-02T06:55:00Z";
const today = "2025-10-02T07:10:00Z";

beforeAll(() => {
  jest.useFakeTimers().setSystemTime(new Date(today));
});

afterAll(() => {
  jest.useRealTimers();
});

afterEach(() => {
  jest.restoreAllMocks();
});

test.each([
  [fixture.on, "on"],
  [fixture.stopped, "stopped"],
  [fixture.missing, "off"],
  [{ preview_authority: { bound: true, sources: { kalshi: { bound: true } } } }, "off"],
  [{ preview_authority: null }, "off"],
])("uses the two per-source bound fields in %j", async (health, state) => {
  jest.spyOn(globalThis, "fetch").mockResolvedValue(Response.json(health));
  await expect(readPreviewLamp(url)).resolves.toMatchObject({ state });
});

test("reports failed and invalid responses as failed reads", async () => {
  jest.spyOn(globalThis, "fetch")
    .mockResolvedValueOnce(new Response(null, { status: 503 }))
    .mockResolvedValueOnce(Response.json(null));
  await expect(readPreviewLamp(url)).rejects.toThrow("failed");
  await expect(readPreviewLamp(url)).rejects.toThrow("invalid");
});

test("a failed read keeps the last result and the Pacific day of that reading", () => {
  jest.mocked(useSWR).mockReturnValue({
    data: { state: "on", at: yesterday }, error: new Error("failed"),
    isLoading: false, isValidating: false, mutate: jest.fn(),
  });
  const html = renderToStaticMarkup(<PreviewAuthorityLamp now={today} />);
  expect(html).toContain('data-preview-lamp="on"');
  expect(html).toContain("not read since");
  expect(html).toContain("11:55 PM PT</time> on Oct 1");
});

test("an unread lamp makes no claim that the preview is off", () => {
  jest.mocked(useSWR).mockReturnValue({
    data: undefined, error: new Error("failed"),
    isLoading: false, isValidating: false, mutate: jest.fn(),
  });
  expect(renderToStaticMarkup(<PreviewAuthorityLamp now={today} />)).toContain("not read yet");
});
