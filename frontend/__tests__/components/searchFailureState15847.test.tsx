import { readFileSync } from "node:fs";
import path from "node:path";
import { renderToStaticMarkup } from "react-dom/server";

import SearchErrorFallback, {
  describeSearchFailure,
  SearchRefreshErrorBanner,
} from "@/components/SearchErrorFallback";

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
  it("renders status-aware heading, safe 500 copy, retry button, and browse next steps on 500 and 429", () => {
    const html500 = renderToStaticMarkup(
      <SearchErrorFallback error={apiError(500, "Server error")} onRetry={() => {}} />,
    );
    expect(html500).toContain("Couldn&#x27;t load this search");
    expect(html500).toContain("The server had a problem. Try again in a moment.");
    expect(html500).not.toContain("Server error");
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
    expect(html429).toContain("We are being rate limited right now. Wait a moment and try again.");
    expect(html429).not.toContain("Rate limit exceeded: 60/minute");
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

  it("strips API paths from 504/500 payloads and JSON parser errors behind plain copy", () => {
    const html504 = renderToStaticMarkup(
      <SearchErrorFallback
        error={apiError(504, "Upstream gateway timed out calling /api/events/search?q=close")}
        onRetry={() => {}}
      />,
    );
    expect(html504).toContain("Couldn&#x27;t load this search");
    expect(html504).toContain("The server had a problem. Try again in a moment.");
    expect(html504).not.toContain("/api/events/search");

    const htmlJson = renderToStaticMarkup(
      <SearchErrorFallback
        error={apiError(500, "Unexpected token '<', \"<html>\" is not valid JSON")}
        onRetry={() => {}}
      />,
    );
    expect(htmlJson).toContain("The server had a problem. Try again in a moment.");
    expect(htmlJson).not.toContain("Unexpected token");
    expect(htmlJson).not.toContain("not valid JSON");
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

  it("renders inline refresh-error banner with 44px retry so prior results stay visible on failed refresh", () => {
    const html = renderToStaticMarkup(
      <SearchRefreshErrorBanner
        error={apiError(503, "Unexpected token '<' is not valid JSON")}
        onRetry={() => {}}
      />,
    );
    expect(html).toContain('data-testid="search-refresh-error"');
    expect(html).toContain("Couldn&#x27;t load this search");
    expect(html).toContain("The server had a problem. Try again in a moment.");
    expect(html).toContain('data-testid="search-refresh-retry"');
    expect(html).toContain("min-h-[44px]");
    expect(html).not.toContain("Unexpected token");

    expect(PAGE_CODE).toContain("SearchRefreshErrorBanner");
    expect(PAGE_CODE).toContain("setRefreshError(nextErr)");
  });

  it("wires SearchErrorFallback in app/search/page.tsx and removes bare window.location.reload ErrorState", () => {
    expect(PAGE_CODE).toContain("SearchErrorFallback");
    expect(PAGE_CODE).not.toContain('message={error}');
    expect(PAGE_CODE).not.toContain("<ErrorState");
  });

  it("hides unrecognized 500 machine codes and exceptions on first load and refresh banner", () => {
    for (const detail of ["ERR_SEARCH_UNAVAILABLE", "RuntimeError: backend worker failed"]) {
      const initialHtml = renderToStaticMarkup(
        <SearchErrorFallback error={apiError(500, detail)} onRetry={() => {}} />,
      );
      expect(initialHtml).toContain("Couldn&#x27;t load this search");
      expect(initialHtml).toContain("The server had a problem. Try again in a moment.");
      expect(initialHtml).not.toContain(detail);

      const refreshHtml = renderToStaticMarkup(
        <SearchRefreshErrorBanner error={apiError(500, detail)} onRetry={() => {}} />,
      );
      expect(refreshHtml).toContain("Couldn&#x27;t load this search");
      expect(refreshHtml).toContain("The server had a problem. Try again in a moment.");
      expect(refreshHtml).not.toContain(detail);
    }
  });

  it("uses safe status wording instead of unrecognized detail codes on 404, 410, and 429 results and 404/410 suggestions", () => {
    const code = "ERR_SEARCH_UNAVAILABLE";
    const expectedByStatus: Array<[number, string, string]> = [
      [404, "Search not found", "This search does not exist, or it has been removed."],
      [410, "This search is no longer listed", "This search was removed from the site and is not coming back."],
      [429, "Too many requests", "We are being rate limited right now. Wait a moment and try again."],
    ];
    for (const [status, heading, body] of expectedByStatus) {
      const initialHtml = renderToStaticMarkup(
        <SearchErrorFallback error={apiError(status, code)} onRetry={() => {}} />,
      );
      expect(initialHtml).toContain(heading);
      expect(initialHtml).toContain(body);
      expect(initialHtml).not.toContain(code);

      const refreshHtml = renderToStaticMarkup(
        <SearchRefreshErrorBanner error={apiError(status, code)} onRetry={() => {}} />,
      );
      expect(refreshHtml).toContain(heading);
      expect(refreshHtml).toContain(body);
      expect(refreshHtml).not.toContain(code);
    }

    const suggest404 = describeSearchFailure(
      apiError(404, code),
      "suggestion list",
    );
    expect(suggest404.title).toBe("Suggestion list not found");
    expect(suggest404.message).toBe("This suggestion list does not exist, or it has been removed.");
    expect(suggest404.message).not.toContain(code);

    const suggest410 = describeSearchFailure(
      apiError(410, code),
      "suggestion list",
    );
    expect(suggest410.title).toBe("This suggestion list is no longer listed");
    expect(suggest410.message).toBe("This suggestion list was removed from the site and is not coming back.");
    expect(suggest410.message).not.toContain(code);
  });

  it("hides HTTP status numbers and internal codes on 400, 403, and 422 results (first load and refresh)", () => {
    const cases: Array<[number, string]> = [
      [422, '[{"loc":["query","q"],"msg":"field required"}]'],
      [400, ""],
      [403, '{"code":"ERR_BLOCKED"}'],
      [400, "ERR_BAD_QUERY"],
      [403, "ERR_FORBIDDEN_SEARCH"],
      [422, "ERR_INVALID_FILTER"],
    ];

    for (const [status, detail] of cases) {
      const initialHtml = renderToStaticMarkup(
        <SearchErrorFallback error={apiError(status, detail)} onRetry={() => {}} />,
      );
      expect(initialHtml).toContain("Couldn&#x27;t load this search");
      expect(initialHtml).toContain("Try again");
      expect(initialHtml).toContain("Browse Discover");
      expect(initialHtml).not.toContain(`(${status})`);
      expect(initialHtml).not.toContain(String(status));
      if (detail) expect(initialHtml).not.toContain("ERR_");

      const refreshHtml = renderToStaticMarkup(
        <SearchRefreshErrorBanner error={apiError(status, detail)} onRetry={() => {}} />,
      );
      expect(refreshHtml).toContain("Couldn&#x27;t load this search");
      expect(refreshHtml).toContain("Try again");
      expect(refreshHtml).not.toContain(`(${status})`);
      expect(refreshHtml).not.toContain(String(status));
      if (detail) expect(refreshHtml).not.toContain("ERR_");

      const suggest = describeSearchFailure(apiError(status, detail), "suggestion list");
      expect(suggest.message).not.toContain(String(status));
      expect(suggest.message).not.toContain("ERR_");
    }
  });
});
