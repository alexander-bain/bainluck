import { readFileSync } from "node:fs";
import path from "node:path";
import { renderToStaticMarkup } from "react-dom/server";

import SearchErrorFallback from "@/components/SearchErrorFallback";

const PAGE_CODE = readFileSync(
  path.join(process.cwd(), "app/search/page.tsx"),
  "utf8",
);

function apiError(status: number | undefined, message: string) {
  const err = new Error(message) as Error & { status?: number };
  if (status !== undefined) err.status = status;
  return err;
}

describe("Search failure state (#15847)", () => {
  it("renders status-aware heading, detail, retry button, and browse next steps on 500 and 429", () => {
    const html500 = renderToStaticMarkup(
      <SearchErrorFallback error={apiError(500, "Server error")} onRetry={() => {}} />,
    );
    expect(html500).toContain("Couldn&#x27;t load this search");
    expect(html500).toContain("Server error");
    expect(html500).toContain("Try again");
    expect(html500).toContain('href="/discover"');
    expect(html500).toContain("Browse Discover");
    expect(html500).not.toMatch(/No results for/i);

    const html429 = renderToStaticMarkup(
      <SearchErrorFallback
        error={apiError(429, "Rate limit exceeded: 60/minute")}
        onRetry={() => {}}
      />,
    );
    expect(html429).toContain("Too many requests");
    expect(html429).toContain("Rate limit exceeded: 60/minute");
    expect(html429).toContain("Try again");
  });

  it("shows plain timeout wording without printing the raw request URL", () => {
    const longQuery = "a".repeat(54);
    const html = renderToStaticMarkup(
      <SearchErrorFallback
        error={apiError(undefined, `Request timeout: /api/events/search?q=${longQuery}`)}
        onRetry={() => {}}
      />,
    );
    expect(html).toContain("Couldn&#x27;t reach the server");
    expect(html).toContain("The request timed out. Wait a moment and try again.");
    expect(html).not.toContain("/api/events/search");
    expect(html).not.toContain(longQuery);
  });

  it("hides raw browser transport errors behind plain retryable copy", () => {
    for (const raw of ["Failed to fetch", "Load failed", "NetworkError when attempting to fetch resource."]) {
      const html = renderToStaticMarkup(
        <SearchErrorFallback error={apiError(undefined, raw)} onRetry={() => {}} />,
      );
      expect(html).toContain("Couldn&#x27;t reach the server");
      expect(html).toContain("We could not load this search. Check your connection and try again.");
      expect(html).not.toContain(raw);
    }
  });

  it("wires SearchErrorFallback in app/search/page.tsx and removes bare window.location.reload ErrorState", () => {
    expect(PAGE_CODE).toContain("SearchErrorFallback");
    expect(PAGE_CODE).not.toContain('message={error}');
    expect(PAGE_CODE).not.toContain("<ErrorState");
  });
});
