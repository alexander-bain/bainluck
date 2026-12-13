/** @jest-environment node */
import fs from "fs";
import path from "path";

import { futuresBoardPrice } from "@/lib/futuresDetailDisplay";
import { formatOpenShareProbability, formatShareProbability } from "@/lib/share";
import { generateMetadata } from "@/app/futures/[id]/layout";

describe("#15165 rendered_percent on market title, link preview, and Call 234 category label", () => {
  const origFetch = globalThis.fetch;

  afterEach(() => {
    globalThis.fetch = origFetch;
  });

  it("prefers server rendered_percent in formatShareProbability, formatOpenShareProbability, and futuresBoardPrice", () => {
    expect(formatShareProbability(0.795)).toBe("80%");
    expect(formatShareProbability(0.795, { rendered: 79 })).toBe("79%");
    expect(formatOpenShareProbability(0.795, { rendered: 79 })).toBe("79%");
    expect(futuresBoardPrice({ probability: 0.795, rendered_percent: 79 })).toBe("79%");
    expect(futuresBoardPrice({ probability: 0.795 })).toBe("80%");
  });

  it("generateMetadata uses outcome rendered_percent (79% instead of 80%) in page title, og:title, and description", async () => {
    globalThis.fetch = (async () =>
      ({
        ok: true,
        status: 200,
        json: async () => ({
          id: 915165,
          name: "Harbor ferry expands by Nov 15, 2025?",
          status: "open",
          market_type: "container_member",
          mutually_exclusive: true,
          llm_sport_category: "entertainment",
          outcomes: [
            { id: 1, name: "Yes", probability: 0.795, rendered_percent: 79 },
            { id: 2, name: "No", probability: 0.205, rendered_percent: 21 },
          ],
        }),
      }) as unknown as Response) as typeof fetch;

    const meta = await generateMetadata({
      params: Promise.resolve({ id: "915165" }),
    });

    expect(meta.title).toContain("79% chance");
    expect(meta.title).not.toContain("80%");
    expect(String(meta.openGraph?.title ?? "")).toContain("79% chance");
    expect(String(meta.openGraph?.title ?? "")).not.toContain("80%");
    expect(String(meta.description ?? "")).toContain("79% chance");
    expect(String(meta.description ?? "")).not.toContain("80%");
  });

  it("Call 234: market page category/sport link uses 'All <category>' instead of 'Part of: <category>'", () => {
    const pageSrc = fs.readFileSync(path.join(process.cwd(), "app/futures/[id]/page.tsx"), "utf-8");
    expect(pageSrc).toContain("All {categoryLinkLabel}");
    expect(pageSrc).toContain("All {sportLinkLabel}");
    expect(pageSrc).not.toContain("Part of: {categoryLinkLabel}");
    expect(pageSrc).not.toContain("Part of: {sportLinkLabel}");
  });
});
