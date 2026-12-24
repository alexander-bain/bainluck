import { ALL_COPY_BANS, SUPPLIER_PROSE_BANS, findBannedCopy } from "@/lib/copyBans";
import { NEEDS_LIST_COPY, PROGRAM_TOP_COPY } from "@/lib/evals/copy";
import { EVALS_COPY_RULES } from "@/lib/evals/copyRules";
import { DISCOVER_MIX_OBSERVATION, STORED_AGE_OBSERVATION } from "@/lib/evals/observations572";
import { SPEED_LOG_SAMPLE } from "@/lib/evals/speed";
import { ageInDays, ageLabel } from "@/lib/evals/truth";

describe("speed 7-day & 24-hour dated record (#14083, #14074)", () => {
  beforeEach(() => {
    jest.useFakeTimers({ now: new Date("2026-12-23T14:30:00Z") });
  });

  afterEach(() => {
    jest.useRealTimers();
  });

  it("holds the Dec 16-23 seven-day HTTP log table and Dec 23 24-hour route shares from #14074", () => {
    expect(SPEED_LOG_SAMPLE.sevenDay.overTwoSec).toBe(7233);
    expect(SPEED_LOG_SAMPLE.sevenDay.reads).toBe(202521);
    expect(SPEED_LOG_SAMPLE.sevenDay.sharePct).toBe(3.6);
    expect(SPEED_LOG_SAMPLE.sevenDay.maxDaySharePct).toBe(4.7);
    expect(SPEED_LOG_SAMPLE.sevenDay.clearedFirstStep).toBe(true);
    expect(SPEED_LOG_SAMPLE.sevenDay.relatedMarketsMissesBar).toBe(true);
    expect(SPEED_LOG_SAMPLE.sevenDay.days).toHaveLength(8);
    expect(SPEED_LOG_SAMPLE.discover).toEqual({ key: "discover", overTwoSec: 96, reads: 3072, sharePct: 3.1 });
    expect(SPEED_LOG_SAMPLE.search).toEqual({ key: "search", overTwoSec: 6, reads: 877, sharePct: 0.7 });
    expect("sports" in SPEED_LOG_SAMPLE).toBe(false);
    expect(SPEED_LOG_SAMPLE.relatedMarkets).toEqual({
      key: "relatedMarkets",
      overTwoSec: 182,
      reads: 807,
      sharePct: 22.6,
    });
    expect(SPEED_LOG_SAMPLE.truth).toEqual({
      kind: "last_run",
      asOf: "2026-12-23T13:48:00Z",
      source: {
        label: "Production log · seven-day and twenty-four-hour reads",
        href: "https://github.com/alexander-bain/bainluck/issues/14074#issuecomment-7996165510",
      },
    });
    expect(ageInDays(SPEED_LOG_SAMPLE.truth.asOf, new Date("2026-12-23T14:30:00Z"))).toBe(0);
    expect(ageLabel(0)).toBe("today");
  });

  it("keeps #14075 single mix separate from blind evidence and #14076 stored age separate from source lag", () => {
    expect(DISCOVER_MIX_OBSERVATION.blindEvidenceMeasured).toBe(false);
    expect(DISCOVER_MIX_OBSERVATION.politicsAndWorldCount).toBe(5);
    expect(DISCOVER_MIX_OBSERVATION.cardsChecked).toBe(10);
    expect(DISCOVER_MIX_OBSERVATION.pastEndDate).toBe(0);
    expect(DISCOVER_MIX_OBSERVATION.settled).toBe(0);
    expect(DISCOVER_MIX_OBSERVATION.truth.source.href).toBe(
      "https://github.com/alexander-bain/bainluck/issues/14075#issuecomment-7996168263"
    );

    expect(STORED_AGE_OBSERVATION.sourceLagMeasured).toBe(false);
    expect(STORED_AGE_OBSERVATION.liveGamesChecked).toBe(20);
    expect(STORED_AGE_OBSERVATION.kalshiLiveMedianSec).toBe(27);
    expect(STORED_AGE_OBSERVATION.kalshiLiveOldestSec).toBe(60);
    expect(STORED_AGE_OBSERVATION.polymarketLiveMedianSec).toBe(24);
    expect(STORED_AGE_OBSERVATION.polymarketLiveOldestSec).toBe(71);
    expect(STORED_AGE_OBSERVATION.polymarketUpcomingMedianHours).toBe(2.0);
    expect(STORED_AGE_OBSERVATION.polymarketUpcomingOldestDays).toBe(6.8);
    expect(STORED_AGE_OBSERVATION.discoverOverOneDayCount).toBe(4);
    expect(STORED_AGE_OBSERVATION.discoverMarketsApprox).toBe(190);
    expect(STORED_AGE_OBSERVATION.truth.source.href).toBe(
      "https://github.com/alexander-bain/bainluck/issues/14076#issuecomment-7996170938"
    );
  });

  it("keeps speed and observation copy free of digits and copy bans", () => {
    const strings = [
      NEEDS_LIST_COPY.speedSevenDayBefore,
      NEEDS_LIST_COPY.speedHighestDayLabel,
      NEEDS_LIST_COPY.speedClearedFirstStep,
      NEEDS_LIST_COPY.speedLeadBefore,
      NEEDS_LIST_COPY.speedDiscoverLabel,
      NEEDS_LIST_COPY.speedSearchLabel,
      NEEDS_LIST_COPY.speedRelatedMarketsLabel,
      NEEDS_LIST_COPY.speedRelatedMissesNote,
      NEEDS_LIST_COPY.speedCoverageNote,
      NEEDS_LIST_COPY.speedOf,
      PROGRAM_TOP_COPY.speedSevenDayBefore,
      PROGRAM_TOP_COPY.speedClearedFirstStep,
      PROGRAM_TOP_COPY.speedRelatedMissesNote,
      PROGRAM_TOP_COPY.speedCoverageNote,
      PROGRAM_TOP_COPY.observationsHeading,
      PROGRAM_TOP_COPY.mixSnapshotTitle,
      PROGRAM_TOP_COPY.mixSnapshotNote,
      PROGRAM_TOP_COPY.storedAgeTitle,
      PROGRAM_TOP_COPY.storedAgeNote,
      SPEED_LOG_SAMPLE.truth.source.label,
      SPEED_LOG_SAMPLE.sevenDay.coverageNote,
      DISCOVER_MIX_OBSERVATION.note,
      STORED_AGE_OBSERVATION.note,
    ];
    for (const s of strings) {
      expect(s).not.toMatch(/\d/);
      expect(findBannedCopy(s, [...ALL_COPY_BANS, ...SUPPLIER_PROSE_BANS, ...EVALS_COPY_RULES])).toEqual([]);
    }
  });
});
