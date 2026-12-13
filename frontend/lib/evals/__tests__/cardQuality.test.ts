import { ALL_COPY_BANS, SUPPLIER_PROSE_BANS, findBannedCopy } from "@/lib/copyBans";
import { CARD_QUALITY_14_NIGHTS } from "@/lib/evals/cardQuality";
import { NEEDS_LIST_COPY } from "@/lib/evals/copy";
import { EVALS_COPY_RULES } from "@/lib/evals/copyRules";
import { ageInDays, ageLabel } from "@/lib/evals/truth";

describe("card quality 14-night dated record (#14083, #12619)", () => {
  beforeEach(() => {
    jest.useFakeTimers({ now: new Date("2026-12-13T08:00:00Z") });
  });

  afterEach(() => {
    jest.useRealTimers();
  });

  it("records writer-written and scheduled rating shares and counts from Speed's #12619 read", () => {
    expect(CARD_QUALITY_14_NIGHTS.nights).toBe(14);
    expect(CARD_QUALITY_14_NIGHTS.writer).toEqual({
      thumbsUp: 53,
      ratings: 54,
      thumbsUpPct: 98.1,
    });
    expect(CARD_QUALITY_14_NIGHTS.scheduled).toEqual({
      thumbsUp: 69,
      ratings: 70,
      thumbsUpPct: 98.6,
    });
    expect(CARD_QUALITY_14_NIGHTS.truth).toEqual({
      kind: "last_run",
      asOf: "2026-12-12T19:21:40Z",
      source: {
        label: "Speed · fourteen-night read",
        href: "https://github.com/alexander-bain/bainluck/issues/12619#issuecomment-7663966972",
      },
    });
    expect(ageInDays(CARD_QUALITY_14_NIGHTS.truth.asOf, new Date("2026-12-13T08:00:00Z"))).toBe(1);
    expect(ageLabel(1)).toBe("1 day ago");
  });

  it("keeps card-quality copy free of digits and copy bans", () => {
    const strings = [
      NEEDS_LIST_COPY.cardQualityLeadBefore,
      NEEDS_LIST_COPY.cardQualityWriterLabel,
      NEEDS_LIST_COPY.cardQualityScheduledLabel,
      NEEDS_LIST_COPY.cardQualityOf,
      NEEDS_LIST_COPY.cardQualityRatingsSuffix,
      CARD_QUALITY_14_NIGHTS.truth.source.label,
    ];
    for (const s of strings) {
      expect(s).not.toMatch(/\d/);
      expect(findBannedCopy(s, [...ALL_COPY_BANS, ...SUPPLIER_PROSE_BANS, ...EVALS_COPY_RULES])).toEqual([]);
    }
  });
});
