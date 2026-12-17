import { readFileSync } from "node:fs";
import path from "node:path";
import { renderToStaticMarkup } from "react-dom/server";

import ErrorMessage from "@/components/ErrorMessage";
import { resolveFuturesLoadError } from "@/lib/futures/loadError";

const PAGE_CODE = readFileSync(
  path.join(process.cwd(), "app/futures/[id]/page.tsx"),
  "utf8",
);

function apiError(status: number | undefined, message: string) {
  const err = new Error(message) as Error & { status?: number };
  if (status !== undefined) err.status = status;
  return err;
}

describe("Futures detail failed vs empty states (#15847)", () => {
  it("never renders Market not found or missing-market prose on 500, 429, or when error detail repeats heading", () => {
    for (const [status, detail] of [
      [500, "Server error"],
      [500, "Couldn't load this market"],
      [503, "Service unavailable"],
      [429, "Rate limit exceeded: 60/minute"],
      [429, "Too many requests"],
      [undefined, ""],
      [undefined, "Couldn't reach the server"],
    ] as const) {
      const view = resolveFuturesLoadError(true, apiError(status, detail));
      expect(view.title).not.toMatch(/not found/i);
      expect(view.retryable).toBe(true);
      expect(view.tone).toBe("error");

      const html = renderToStaticMarkup(
        <ErrorMessage
          title={view.title}
          message={view.message}
          tone={view.tone}
          onRetry={() => {}}
        />,
      );
      expect(html).not.toMatch(/Market not found/i);
      expect(html).not.toContain("does not exist");
      expect(html).toContain("Tap to retry");
      expect(html).toContain("text-accent-danger");
    }
  });

  it("drops synthetic absence wording returned on 429 or 500 and wraps long unspaced errors", () => {
    for (const [status, detail] of [
      [429, "Market not found"],
      [500, "This market does not exist"],
    ] as const) {
      const view = resolveFuturesLoadError(true, apiError(status, detail));
      expect(view.retryable).toBe(true);
      expect(view.message).not.toMatch(/not found|does not exist/i);
    }

    const html = renderToStaticMarkup(
      <ErrorMessage
        title="Couldn't load this market"
        message={"x".repeat(100)}
        tone="error"
        onRetry={() => {}}
      />,
    );
    expect(html).toContain("min-w-0");
    expect(html).toContain("overflow-wrap:anywhere");

    const raw500 = resolveFuturesLoadError(true, apiError(500, "Internal traceback from worker"));
    expect(raw500.message).not.toContain("Internal traceback");
    expect(raw500.retryable).toBe(true);

    const raw410 = resolveFuturesLoadError(true, apiError(410, "Deprecated table futures_v1 removed"));
    expect(raw410.message).not.toContain("futures_v1");
    expect(raw410.retryable).toBe(false);

    const raw429Type = resolveFuturesLoadError(true, apiError(429, "TypeError: cannot read property id of null"));
    expect(raw429Type.message).toBe("We are being rate limited right now. Wait a moment and try again.");
    expect(raw429Type.retryable).toBe(true);

    const token39 = "a".repeat(39);
    const raw429Token = resolveFuturesLoadError(true, apiError(429, token39));
    expect(raw429Token.message).toBe("We are being rate limited right now. Wait a moment and try again.");
    expect(raw429Token.retryable).toBe(true);

    const raw404Fixture = resolveFuturesLoadError(true, apiError(404, "FixtureError: index out of range"));
    expect(raw404Fixture.message).toBe("This market does not exist, or it has been removed.");
    expect(raw404Fixture.retryable).toBe(false);

    const long100 = resolveFuturesLoadError(true, apiError(undefined, "x".repeat(100)));
    expect(long100.message).not.toContain("x".repeat(24));
  });

  it("renders a single non-duplicate neutral not-found answer without retry on 404 or invalid id", () => {
    const missing = resolveFuturesLoadError(true, apiError(404, "Market not found"));
    expect(missing).toEqual({
      title: "Market not found",
      message: "This market does not exist, or it has been removed.",
      retryable: false,
      tone: "info",
    });

    const invalid = resolveFuturesLoadError(false, null);
    expect(invalid.title).toBe("Market not found");
    expect(invalid.retryable).toBe(false);
    expect(invalid.tone).toBe("info");

    const html = renderToStaticMarkup(
      <ErrorMessage
        title={missing.title}
        message={missing.message}
        tone={missing.tone}
        onRetry={missing.retryable ? () => {} : undefined}
      />,
    );
    expect(html.match(/Market not found/g)).toHaveLength(1);
    expect(html).not.toContain("Tap to retry");
    expect(html).toContain("text-text-secondary");
  });

  it("wires resolveFuturesLoadError in futures/[id]/page.tsx and preserves loaded market on transient marketError", () => {
    expect(PAGE_CODE).toContain("resolveFuturesLoadError(isValidId, marketError)");
    expect(PAGE_CODE).not.toContain("marketError ||\n    !market");
    expect(PAGE_CODE).toContain('href="/search"');
  });
});
