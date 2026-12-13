import { ALL_COPY_BANS, SUPPLIER_PROSE_BANS, findBannedCopy } from "@/lib/copyBans";
import { NEEDS_LIST_COPY } from "@/lib/evals/copy";
import { EVALS_COPY_RULES } from "@/lib/evals/copyRules";
import { SPEED_LOG_SAMPLE } from "@/lib/evals/speed";
import { ageInDays, ageLabel } from "@/lib/evals/truth";

describe("speed 24-hour dated record (#14083, #14074)", () => {
  beforeEach(() => {
    jest.useFakeTimers({ now: new Date("2026-12-13T12:00:00Z") });
  });

  afterEach(() => {
    jest.useRealTimers();
  });

  it("holds the Nov 30 twenty-four-hour HTTP log shares from #14074", () => {
    expect(SPEED_LOG_SAMPLE.discover).toEqual({ key: "discover", overTwoSec: 475, reads: 3288, sharePct: 14.4 });
    expect(SPEED_LOG_SAMPLE.search).toEqual({ key: "search", overTwoSec: 53, reads: 731, sharePct: 7.3 });
    expect(SPEED_LOG_SAMPLE.sports).toEqual({ key: "sports", overTwoSec: 7, reads: 309, sharePct: 2.3 });
    expect(SPEED_LOG_SAMPLE.myTeams).toEqual({ key: "myTeams", overTwoSec: 10, reads: 18, sharePct: null });
    expect(SPEED_LOG_SAMPLE.truth).toEqual({
      kind: "last_run",
      asOf: "2026-12-01T01:54:00Z",
      source: {
        label: "Production log · twenty-four hours",
        href: "https://github.com/alexander-bain/bainluck/issues/14074#issuecomment-7298036405",
      },
    });
    expect(ageInDays(SPEED_LOG_SAMPLE.truth.asOf, new Date("2026-12-13T12:00:00Z"))).toBe(13);
    expect(ageLabel(13)).toBe("13 days ago");
  });

  it("keeps speed copy free of digits and copy bans", () => {
    const strings = [
      NEEDS_LIST_COPY.speedLeadBefore,
      NEEDS_LIST_COPY.speedDiscoverLabel,
      NEEDS_LIST_COPY.speedSearchLabel,
      NEEDS_LIST_COPY.speedSportsLabel,
      NEEDS_LIST_COPY.speedMyTeamsLabel,
      NEEDS_LIST_COPY.speedOf,
      SPEED_LOG_SAMPLE.truth.source.label,
    ];
    for (const s of strings) {
      expect(s).not.toMatch(/\d/);
      expect(findBannedCopy(s, [...ALL_COPY_BANS, ...SUPPLIER_PROSE_BANS, ...EVALS_COPY_RULES])).toEqual([]);
    }
  });
});
