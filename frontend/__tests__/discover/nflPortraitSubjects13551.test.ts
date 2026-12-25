import { futuresGroupKey } from "@/lib/discover/groupKey";

describe("Discover NFL portrait subjects", () => {
  it.each([
    "Jalen Hurts 2030-31 Regular Season Passing Touchdowns",
    "Brian Thomas Jr. 2030-31 Regular Season Receptions",
    "Nico Collins 2030-31 Regular Season Receiving Yards",
    "Jahmyr Gibbs 2030-31 Regular Season Rushing Yards",
  ])("keeps the price and portrait on the player's own card for %s", subject => {
    expect(futuresGroupKey("Pro Football: " + subject)).toBeNull();
  });

  it("leaves other colon subjects alone", () => {
    expect(futuresGroupKey("Pro Football: 2031 NFC Champion")).toBe("Pro Football");
    expect(futuresGroupKey("College Football: Winner")).toBe("College Football");
    expect(futuresGroupKey("Example Open: Top 10")).toBe("Example Open");
  });
});
