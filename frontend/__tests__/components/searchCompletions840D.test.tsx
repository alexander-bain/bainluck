import { readFileSync } from "node:fs";
import path from "node:path";

import {
  completionTypeLabel,
  filterCatalogCompletions,
} from "@/lib/searchSuggestionDisplay";
import type { SearchCompletion, TypeaheadSuggestion } from "@/lib/api";

const SEARCH_BAR_CODE = readFileSync(
  path.join(process.cwd(), "components/SearchBar.tsx"),
  "utf8",
);
const MOBILE_OVERLAY_CODE = readFileSync(
  path.join(process.cwd(), "components/MobileSearchOverlay.tsx"),
  "utf8",
);

describe("840: D search catalog completions while typing", () => {
  it("deduplicates catalog completions already shown in typeahead suggestions and preserves new titles", () => {
    const completions: SearchCompletion[] = [
      { text: "Tavora", type: "team", team_slug: "tavora", sport_key: "soccer_epl" },
      { text: "Tavora Symphony Wins Award", type: "futures", market_id: 301 },
      { text: "Tavora at Harbor Rovers", type: "event", event_id: 401, sport_key: "soccer_epl" },
      { text: "North Tavora", type: "team", team_slug: "north-tavora", sport_key: "basketball_nba" },
    ];
    const suggestions: TypeaheadSuggestion[] = [
      { type: "team", text: "Tavora", sport_key: "soccer_epl" },
    ];

    const filtered = filterCatalogCompletions(completions, suggestions);
    expect(filtered.map((c) => c.text)).toEqual([
      "Tavora Symphony Wins Award",
      "Tavora at Harbor Rovers",
      "North Tavora",
    ]);
    expect(filtered.map((c) => completionTypeLabel(c.type))).toEqual([
      "Market",
      "Game",
      "Team",
    ]);
  });

  it("wires fetchSearchCompletions and shared helpers into both SearchBar and MobileSearchOverlay", () => {
    for (const code of [SEARCH_BAR_CODE, MOBILE_OVERLAY_CODE]) {
      expect(code).toContain("fetchSearchCompletions");
      expect(code).toContain("filterCatalogCompletions");
      expect(code).toContain("completionTypeLabel");
      expect(code).toContain('data-testid="search-completions"');
      expect(code).toContain('data-testid="search-completion"');
    }
  });
});
