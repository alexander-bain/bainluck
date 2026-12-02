import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

jest.mock("@/hooks", () => ({
  usePageTracking: jest.fn(),
  useScrollDepth: jest.fn(),
  useEngagementTime: jest.fn(),
}));

import PrivacyPage from "../app/privacy/page";

describe("#12031 /privacy discloses search query logging and 90-day retention", () => {
  it("explains raw search text is kept 90 days, then aggregated and deleted", () => {
    const html = renderToStaticMarkup(<PrivacyPage />);
    expect(html).toContain("Search Queries");
    expect(html).toContain("90 days");
    expect(html).toMatch(/aggregat/i);
    expect(html).toMatch(/delet/i);
  });
});
