import fs from "fs";
import path from "path";
import { areSportsLowerSectionsSettled } from "@/lib/sports/lowerSectionsHoldStill";

const PAGE = path.resolve(__dirname, "../../app/sports/page.tsx");

describe("/sports hold-still (#14341)", () => {
  test("holds lower sections until deferred finishedLookup, groupedData, and needed hierarchy settle", () => {
    expect(
      areSportsLowerSectionsSettled({
        hasFeedData: false,
        finishedLookup: undefined,
        finishedLookupError: undefined,
        groupedData: undefined,
        groupedError: undefined,
        hierarchyNeeded: false,
        hierarchyData: undefined,
        hierarchyError: undefined,
      }),
    ).toBe(false);

    // feedData + groupedData arrived, but deferred finishedLookup is still in flight
    expect(
      areSportsLowerSectionsSettled({
        hasFeedData: true,
        finishedLookup: undefined,
        finishedLookupError: undefined,
        groupedData: { feed: [] },
        groupedError: undefined,
        hierarchyNeeded: false,
        hierarchyData: undefined,
        hierarchyError: undefined,
      }),
    ).toBe(false);

    // capped Finished section still waits for hierarchyData so links never shove Props/Top Markets
    expect(
      areSportsLowerSectionsSettled({
        hasFeedData: true,
        finishedLookup: { items: [] },
        finishedLookupError: undefined,
        groupedData: { feed: [] },
        groupedError: undefined,
        hierarchyNeeded: true,
        hierarchyData: undefined,
        hierarchyError: undefined,
      }),
    ).toBe(false);

    // Settles when finishedLookup + groupedData + needed hierarchy resolve (or error)
    expect(
      areSportsLowerSectionsSettled({
        hasFeedData: true,
        finishedLookup: { items: [] },
        finishedLookupError: undefined,
        groupedData: { feed: [] },
        groupedError: undefined,
        hierarchyNeeded: true,
        hierarchyData: { sports: [] },
        hierarchyError: undefined,
      }),
    ).toBe(true);

    expect(
      areSportsLowerSectionsSettled({
        hasFeedData: true,
        finishedLookup: undefined,
        finishedLookupError: new Error("timeout"),
        groupedData: undefined,
        groupedError: new Error("timeout"),
        hierarchyNeeded: true,
        hierarchyData: undefined,
        hierarchyError: new Error("timeout"),
      }),
    ).toBe(true);
  });

  test("app/sports/page.tsx gates lower sections together and uses fade-only card entry", () => {
    const src = fs.readFileSync(PAGE, "utf8");
    expect(src).toContain("areSportsLowerSectionsSettled");
    expect(src).toContain("lowerSectionsSettled && finishedSection.shown.length > 0");
    expect(src).toContain("lowerSectionsSettled && admittedPropRows.length > 0");
    expect(src).toContain("lowerSectionsSettled && marketsSection");
    expect(src).toContain("<GroupedFeedRenderer items={admittedPropRows} compact fadeOnly />");
    expect(src).not.toContain("y: 8");
  });
});
