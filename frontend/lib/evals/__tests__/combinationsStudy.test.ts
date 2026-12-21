import COMBINATIONS_RAW from "@/lib/evals/data/combinations-study-2026-12-21.json";
import {
  COMBINATION_ROUND_ORDER,
  combinationsStudyTruth,
  formatPValue,
  formatPercent,
  greatOrKeepCount,
  loadCombinationsStudy,
  otherCount,
  singlesStudyTruth,
} from "@/lib/evals/combinationsStudy";

function cloneRaw() {
  return JSON.parse(JSON.stringify(COMBINATIONS_RAW));
}

beforeEach(() => {
  jest.useFakeTimers({ now: new Date("2026-12-21T20:00:00Z") });
});

afterEach(() => {
  jest.useRealTimers();
});

describe("loadCombinationsStudy", () => {
  it("loads the committed aggregate study record and exposes FigureTruth", () => {
    const study = loadCombinationsStudy();
    expect(study).not.toBeNull();
    expect(study?.as_of).toBe(COMBINATIONS_RAW.as_of);
    expect(COMBINATION_ROUND_ORDER).toEqual(["first_try", "round_one", "round_two"]);
    expect(greatOrKeepCount(study!.rounds.first_try)).toBe(4);
    expect(otherCount(study!.rounds.first_try)).toBe(46);
    expect(greatOrKeepCount(study!.rounds.round_one)).toBe(31);
    expect(otherCount(study!.rounds.round_one)).toBe(19);
    expect(greatOrKeepCount(study!.rounds.round_two)).toBe(45);
    expect(otherCount(study!.rounds.round_two)).toBe(5);
    expect(study?.rounds.round_two.unreserved_total).toBe(32);
    expect(study?.rounds.round_two.unreserved_great).toBe(9);
    expect(study?.rounds.round_two.unreserved_keep).toBe(19);

    const w3 = study!.wave_three_prospective;
    expect(w3.cumulative_cards).toBe(350);
    expect(w3.discover.overall).toEqual({ total: 50, great: 10, keep: 19, fix: 0, dull: 21, drop: 0 });
    expect(greatOrKeepCount(w3.discover.groups.top_ranked)).toBe(17);
    expect(greatOrKeepCount(w3.discover.groups.overlooked)).toBe(8);
    expect(greatOrKeepCount(w3.discover.groups.live_top)).toBe(4);
    expect(greatOrKeepCount(w3.discover.groups.random_control)).toBe(0);
    expect(w3.combinations.overall).toEqual({ total: 50, great: 12, keep: 16, fix: 0, dull: 22, drop: 0 });
    expect(greatOrKeepCount(w3.combinations.groups.verified_model)).toBe(28);
    expect(greatOrKeepCount(w3.combinations.groups.matched_control)).toBe(0);

    const truth = combinationsStudyTruth(study!);
    expect(truth.kind).toBe("last_run");
    expect(truth.asOf).toBe(COMBINATIONS_RAW.as_of);
    expect(truth.source.href).toContain("/issues/14077#issuecomment-7922514154");

    const singlesTruth = singlesStudyTruth(study!);
    expect(singlesTruth.kind).toBe("last_run");
    expect(singlesTruth.asOf).toBe(COMBINATIONS_RAW.as_of);
    expect(singlesTruth.source.href).toContain("/issues/14083#issuecomment-7922513689");
  });

  it("formats aggregate percentages and small p-values accurately", () => {
    expect(formatPercent(17, 18)).toBe("94.4%");
    expect(formatPercent(4, 18)).toBe("22.2%");
    expect(formatPValue(0.03)).toBe("0.030");
    expect(formatPValue(0.00001)).toBe("0.00001");
    expect(formatPValue(0.00033)).toBe("0.00033");
    expect(formatPValue(0.046)).toBe("0.046");
    expect(formatPValue(0.000063)).toBe("0.000063");
  });

  it("rejects extra fields so private records cannot sneak in", () => {
    const withExtra = cloneRaw();
    withExtra.title = "private";
    expect(loadCombinationsStudy(withExtra)).toBeNull();

    const roundExtra = cloneRaw();
    roundExtra.rounds.first_try.ticker = "ABC";
    expect(loadCombinationsStudy(roundExtra)).toBeNull();

    const w3Extra = cloneRaw();
    w3Extra.wave_three_prospective.discover.query = "secret";
    expect(loadCombinationsStudy(w3Extra)).toBeNull();
  });

  it("rejects bad dates", () => {
    const badDate = cloneRaw();
    badDate.as_of = "2026-02-30";
    expect(loadCombinationsStudy(badDate)).toBeNull();
  });

  it("rejects rounds whose grade counts do not sum to total", () => {
    const badSum = cloneRaw();
    badSum.rounds.round_one.dull += 1;
    expect(loadCombinationsStudy(badSum)).toBeNull();

    const badFirst = cloneRaw();
    badFirst.rounds.first_try.keep = 10;
    expect(loadCombinationsStudy(badFirst)).toBeNull();

    const badSingles = cloneRaw();
    badSingles.singles_rounds.round_two.great += 1;
    expect(loadCombinationsStudy(badSingles)).toBeNull();
  });

  it("rejects impossible unreserved subsets", () => {
    const badUnreservedTotal = cloneRaw();
    badUnreservedTotal.rounds.round_one.unreserved_total = 51;
    expect(loadCombinationsStudy(badUnreservedTotal)).toBeNull();

    const badUnreservedGreat = cloneRaw();
    badUnreservedGreat.rounds.round_two.unreserved_great = 17;
    expect(loadCombinationsStudy(badUnreservedGreat)).toBeNull();

    const badReservedRemainder = cloneRaw();
    badReservedRemainder.rounds.round_two.unreserved_total = 49;
    badReservedRemainder.rounds.round_two.unreserved_great = 0;
    badReservedRemainder.rounds.round_two.unreserved_keep = 0;
    expect(loadCombinationsStudy(badReservedRemainder)).toBeNull();
  });

  it("rejects inconsistent component check counts", () => {
    const badGreat = cloneRaw();
    badGreat.component_check.great_combinations = 26;
    expect(loadCombinationsStudy(badGreat)).toBeNull();

    const badAllDull = cloneRaw();
    badAllDull.component_check.great_from_all_dull_parts = 8;
    expect(loadCombinationsStudy(badAllDull)).toBeNull();

    const badBeat = cloneRaw();
    badBeat.component_check.beat_best_part = 20;
    expect(loadCombinationsStudy(badBeat)).toBeNull();

    // Great wholes with no Great part must strictly beat their best part.
    const impossibleZeroBeats = cloneRaw();
    impossibleZeroBeats.component_check.beat_best_part = 0;
    expect(loadCombinationsStudy(impossibleZeroBeats)).toBeNull();

    // Every Great whole must at least match its best part.
    const impossibleMatchedLtGreat = cloneRaw();
    impossibleMatchedLtGreat.component_check.matched_or_beat_best_part = 15;
    expect(loadCombinationsStudy(impossibleMatchedLtGreat)).toBeNull();

    // Ties + extra beats must cover Great wholes that had a Great part (16 - 7 = 9).
    const impossibleTieGap = cloneRaw();
    impossibleTieGap.component_check.matched_or_beat_best_part = 16;
    impossibleTieGap.component_check.beat_best_part = 8;
    expect(loadCombinationsStudy(impossibleTieGap)).toBeNull();
  });

  it("rejects inconsistent Wave 3 prospective totals and families", () => {
    const badDiscoverSum = cloneRaw();
    badDiscoverSum.wave_three_prospective.discover.groups.top_ranked.great += 1;
    expect(loadCombinationsStudy(badDiscoverSum)).toBeNull();

    const badComboFamilies = cloneRaw();
    badComboFamilies.wave_three_prospective.combinations.families.civic_collisions.playable = 2;
    expect(loadCombinationsStudy(badComboFamilies)).toBeNull();

    const badCumulative = cloneRaw();
    badCumulative.wave_three_prospective.cumulative_cards = 50;
    expect(loadCombinationsStudy(badCumulative)).toBeNull();

    const badAuc = cloneRaw();
    badAuc.wave_three_prospective.discover.ranking.auc_playable = 1.2;
    expect(loadCombinationsStudy(badAuc)).toBeNull();
  });
});
