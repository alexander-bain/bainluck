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
  waveFiveStudyTruth,
  waveFourStudyTruth,
  waveSevenBExactTruth,
  waveSevenBStudyTruth,
  waveSixFreshnessTruth,
  waveSixStudyTruth,
  waveThreeStudyTruth,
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
  it("loads the committed aggregate study record and exposes distinct per-wave FigureTruth links", () => {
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

    const w4 = study!.wave_four_prospective;
    expect(w4.cumulative_cards).toBe(450);
    expect(w4.discover.overall).toEqual({ total: 50, great: 10, keep: 21, fix: 0, dull: 19, drop: 0 });
    expect(greatOrKeepCount(w4.discover.groups.top_ranked)).toBe(13);
    expect(greatOrKeepCount(w4.discover.groups.overlooked)).toBe(16);
    expect(greatOrKeepCount(w4.discover.layouts.two_choice)).toBe(19);
    expect(greatOrKeepCount(w4.discover.layouts.multi_row)).toBe(12);
    expect(w4.combinations.overall).toEqual({ total: 50, great: 3, keep: 10, fix: 0, dull: 36, drop: 1 });
    expect(greatOrKeepCount(w4.combinations.groups.ordinary_parts)).toBe(4);
    expect(greatOrKeepCount(w4.combinations.groups.model_top)).toBe(9);
    expect(greatOrKeepCount(w4.combinations.groups.matched_control)).toBe(0);
    expect(w4.combinations.great_from_low_standalone_parts).toBe(3);

    const truth = combinationsStudyTruth(study!);
    expect(truth.kind).toBe("last_run");
    expect(truth.asOf).toBe(COMBINATIONS_RAW.as_of);
    expect(truth.source.href).toContain("/issues/14077#issuecomment-7922514154");

    const singlesTruth = singlesStudyTruth(study!);
    expect(singlesTruth.kind).toBe("last_run");
    expect(singlesTruth.asOf).toBe(COMBINATIONS_RAW.as_of);
    expect(singlesTruth.source.href).toContain("/issues/14083#issuecomment-7922513689");

    const w3Truth = waveThreeStudyTruth(study!);
    expect(w3Truth.kind).toBe("last_run");
    expect(w3Truth.asOf).toBe(COMBINATIONS_RAW.as_of);
    expect(w3Truth.source.href).toContain("/issues/14083#issuecomment-7925935308");

    const w4Truth = waveFourStudyTruth(study!);
    expect(w4Truth.kind).toBe("last_run");
    expect(w4Truth.asOf).toBe(COMBINATIONS_RAW.as_of);
    expect(w4Truth.source.href).toContain("/issues/14083#issuecomment-7926566975");

    const w5 = study!.wave_five_prospective;
    expect(w5.cumulative_cards).toBe(550);
    expect(w5.discover.overall).toEqual({ total: 50, great: 8, keep: 15, fix: 1, dull: 26, drop: 0 });
    expect(w5.discover.ranking.great_outside_old_screen).toBe(8);
    expect(w5.combinations.overall).toEqual({ total: 50, great: 2, keep: 8, fix: 0, dull: 40, drop: 0 });
    expect(w5.combinations.ranking.rubric_auc_great_model).toBe(0.928);
    expect(w5.combinations.ranking.combined_auc_great_model).toBe(0.961);

    const w5Truth = waveFiveStudyTruth(study!);
    expect(w5Truth.kind).toBe("last_run");
    expect(w5Truth.asOf).toBe(COMBINATIONS_RAW.as_of);
    expect(w5Truth.source.href).toContain("/issues/14083#issuecomment-7927062938");

    const w6 = study!.wave_six_prospective;
    expect(w6.cumulative_cards).toBe(650);
    expect(w6.discover.overall).toEqual({ total: 50, great: 16, keep: 22, fix: 0, dull: 12, drop: 0 });
    expect(w6.combinations.overall).toEqual({ total: 50, great: 4, keep: 13, fix: 0, dull: 33, drop: 0 });
    expect(w6.topic_diagnostic.low_interest).toEqual({ total: 13, great: 0, keep: 2, dull: 11 });
    expect(w6.topic_diagnostic.mainstream).toEqual({ total: 87, great: 20, keep: 33, dull: 34 });

    const w6Truth = waveSixStudyTruth(study!);
    expect(w6Truth.kind).toBe("last_run");
    expect(w6Truth.asOf).toBe(COMBINATIONS_RAW.as_of);
    expect(w6Truth.source.href).toContain("/issues/14083#issuecomment-7927740810");

    const w6Freshness = waveSixFreshnessTruth(study!);
    expect(w6Freshness.kind).toBe("last_run");
    expect(w6Freshness.asOf).toBe(COMBINATIONS_RAW.as_of);
    expect(w6Freshness.source.href).toContain("/issues/14083#issuecomment-7928311647");
    expect(w6.combinations.fresh_vs_archived_control).toEqual({ fresh: 0, archived: 10 });

    const w7b = study!.wave_seven_b_prospective;
    expect(w7b.cumulative_cards).toBe(750);
    expect(w7b.discover.overall).toEqual({ total: 50, great: 8, keep: 8, fix: 0, dull: 34, drop: 0 });
    expect(w7b.combinations.overall).toEqual({ total: 50, great: 2, keep: 5, fix: 0, dull: 43, drop: 0 });
    expect(w7b.combinations.ranking.rubric_auc_great_model).toBe(0.936);

    const w7bTruth = waveSevenBStudyTruth(study!);
    expect(w7bTruth.kind).toBe("last_run");
    expect(w7bTruth.asOf).toBe(COMBINATIONS_RAW.as_of);
    expect(w7bTruth.source.href).toContain("/issues/14083#issuecomment-7932730929");

    const w7bExact = waveSevenBExactTruth(study!);
    expect(w7bExact.kind).toBe("last_run");
    expect(w7bExact.asOf).toBe(COMBINATIONS_RAW.as_of);
    expect(w7bExact.source.href).toContain("/issues/14083#issuecomment-7933749571");
  });

  it("formats aggregate percentages and small p-values accurately", () => {
    expect(formatPercent(17, 18)).toBe("94.4%");
    expect(formatPercent(19, 23)).toBe("82.6%");
    expect(formatPercent(12, 27)).toBe("44.4%");
    expect(formatPValue(0.03)).toBe("0.030");
    expect(formatPValue(0.04)).toBe("0.040");
    expect(formatPValue(0.00001)).toBe("0.00001");
    expect(formatPValue(0.00033)).toBe("0.00033");
    expect(formatPValue(0.046)).toBe("0.046");
    expect(formatPValue(0.009)).toBe("0.0090");
    expect(formatPValue(0.0084)).toBe("0.0084");
    expect(formatPValue(0.0022)).toBe("0.0022");
    expect(formatPValue(0.000047)).toBe("0.000047");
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

    const w4Extra = cloneRaw();
    w4Extra.wave_four_prospective.combinations.title = "secret";
    expect(loadCombinationsStudy(w4Extra)).toBeNull();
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

    const impossibleZeroBeats = cloneRaw();
    impossibleZeroBeats.component_check.beat_best_part = 0;
    expect(loadCombinationsStudy(impossibleZeroBeats)).toBeNull();

    const impossibleMatchedLtGreat = cloneRaw();
    impossibleMatchedLtGreat.component_check.matched_or_beat_best_part = 15;
    expect(loadCombinationsStudy(impossibleMatchedLtGreat)).toBeNull();

    const impossibleTieGap = cloneRaw();
    impossibleTieGap.component_check.matched_or_beat_best_part = 16;
    impossibleTieGap.component_check.beat_best_part = 8;
    expect(loadCombinationsStudy(impossibleTieGap)).toBeNull();
  });

  it("rejects inconsistent Wave 3 and Wave 4 prospective totals and families", () => {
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

    const badW4Layout = cloneRaw();
    badW4Layout.wave_four_prospective.discover.layouts.two_choice.dull += 1;
    expect(loadCombinationsStudy(badW4Layout)).toBeNull();

    const badW4Drop = cloneRaw();
    badW4Drop.wave_four_prospective.combinations.groups.model_top.drop = 0;
    expect(loadCombinationsStudy(badW4Drop)).toBeNull();

    const badW4Families = cloneRaw();
    badW4Families.wave_four_prospective.combinations.families.open_ended_scout.playable = 9;
    expect(loadCombinationsStudy(badW4Families)).toBeNull();

    const badW4Cumulative = cloneRaw();
    badW4Cumulative.wave_four_prospective.cumulative_cards = 400;
    expect(loadCombinationsStudy(badW4Cumulative)).toBeNull();

    const badW5Fix = cloneRaw();
    badW5Fix.wave_five_prospective.discover.layouts.two_choice.fix = 0;
    expect(loadCombinationsStudy(badW5Fix)).toBeNull();

    const badW5Families = cloneRaw();
    badW5Families.wave_five_prospective.combinations.families.longshot_comparisons.playable = 3;
    expect(loadCombinationsStudy(badW5Families)).toBeNull();

    const badW5Cumulative = cloneRaw();
    badW5Cumulative.wave_five_prospective.cumulative_cards = 500;
    expect(loadCombinationsStudy(badW5Cumulative)).toBeNull();
  });

  it("rejects top_twenty blocks whose total is not exactly 20", () => {
    const cases: Array<{ total: number; great: number; keep: number; dull: number }> = [
      { total: 1, great: 1, keep: 0, dull: 0 },
      { total: 19, great: 8, keep: 6, dull: 5 },
      { total: 21, great: 8, keep: 7, dull: 6 },
    ];
    for (const block of cases) {
      const badW3 = cloneRaw();
      badW3.wave_three_prospective.discover.ranking.top_twenty = block;
      expect(loadCombinationsStudy(badW3)).toBeNull();

      const badW4 = cloneRaw();
      badW4.wave_four_prospective.discover.ranking.top_twenty = block;
      expect(loadCombinationsStudy(badW4)).toBeNull();
    }
  });

  it("rejects inconsistent Wave 6 strata ratio, topics, and cumulative totals", () => {
    const badRatio = cloneRaw();
    badRatio.wave_six_prospective.combinations.option_strata.pairs.control.total = 5;
    expect(loadCombinationsStudy(badRatio)).toBeNull();

    const badTopic = cloneRaw();
    badTopic.wave_six_prospective.topic_diagnostic.low_interest.dull = 10;
    expect(loadCombinationsStudy(badTopic)).toBeNull();

    const badCum = cloneRaw();
    badCum.wave_six_prospective.cumulative_cards = 600;
    expect(loadCombinationsStudy(badCum)).toBeNull();

    // Swapping 1 fresh Great for 1 archived Dull must fail reconciliation against arms.
    const badSwap = cloneRaw();
    badSwap.wave_six_prospective.discover.fresh_vs_archived.fresh.great -= 1;
    badSwap.wave_six_prospective.discover.fresh_vs_archived.fresh.dull += 1;
    badSwap.wave_six_prospective.discover.fresh_vs_archived.archived.great += 1;
    badSwap.wave_six_prospective.discover.fresh_vs_archived.archived.dull -= 1;
    expect(loadCombinationsStudy(badSwap)).toBeNull();

    // Control freshness counts must be exactly { fresh: 0, archived: 10 }.
    const badCtrlFresh = cloneRaw();
    badCtrlFresh.wave_six_prospective.combinations.fresh_vs_archived_control = { fresh: 1, archived: 9 };
    expect(loadCombinationsStudy(badCtrlFresh)).toBeNull();

    // Swapping 1 fresh Great for 1 archived Keep must fail (all 4 Great combos were fresh).
    const badGreatKeepSwap = cloneRaw();
    badGreatKeepSwap.wave_six_prospective.combinations.fresh_vs_archived_model.fresh.great -= 1;
    badGreatKeepSwap.wave_six_prospective.combinations.fresh_vs_archived_model.fresh.keep += 1;
    badGreatKeepSwap.wave_six_prospective.combinations.fresh_vs_archived_model.archived.great += 1;
    badGreatKeepSwap.wave_six_prospective.combinations.fresh_vs_archived_model.archived.keep -= 1;
    expect(loadCombinationsStudy(badGreatKeepSwap)).toBeNull();

    // Shifting 1 model Dull + total (29 fresh / 11 archived) must fail.
    const badDullShift = cloneRaw();
    badDullShift.wave_six_prospective.combinations.fresh_vs_archived_model.fresh.total -= 1;
    badDullShift.wave_six_prospective.combinations.fresh_vs_archived_model.fresh.dull -= 1;
    badDullShift.wave_six_prospective.combinations.fresh_vs_archived_model.archived.total += 1;
    badDullShift.wave_six_prospective.combinations.fresh_vs_archived_model.archived.dull += 1;
    expect(loadCombinationsStudy(badDullShift)).toBeNull();

    // Keeping 30/10 and 4/0 Great fixed while swapping 1 fresh plain Keep for 1 archived Dull (14/30 vs 3/10) must fail.
    const badKeepDullSwap = cloneRaw();
    badKeepDullSwap.wave_six_prospective.combinations.fresh_vs_archived_model.fresh.keep -= 1;
    badKeepDullSwap.wave_six_prospective.combinations.fresh_vs_archived_model.fresh.dull += 1;
    badKeepDullSwap.wave_six_prospective.combinations.fresh_vs_archived_model.archived.keep += 1;
    badKeepDullSwap.wave_six_prospective.combinations.fresh_vs_archived_model.archived.dull -= 1;
    expect(loadCombinationsStudy(badKeepDullSwap)).toBeNull();
  });

  it("rejects Wave 7B freshness swaps and cumulative regressions", () => {
    const badModelSwap = cloneRaw();
    badModelSwap.wave_seven_b_prospective.combinations.fresh_vs_archived_model.fresh.keep -= 1;
    badModelSwap.wave_seven_b_prospective.combinations.fresh_vs_archived_model.fresh.dull += 1;
    badModelSwap.wave_seven_b_prospective.combinations.fresh_vs_archived_model.archived.keep += 1;
    badModelSwap.wave_seven_b_prospective.combinations.fresh_vs_archived_model.archived.dull -= 1;
    expect(loadCombinationsStudy(badModelSwap)).toBeNull();

    const badCtrlSwap = cloneRaw();
    badCtrlSwap.wave_seven_b_prospective.combinations.fresh_vs_archived_control.fresh.great -= 1;
    badCtrlSwap.wave_seven_b_prospective.combinations.fresh_vs_archived_control.fresh.dull += 1;
    badCtrlSwap.wave_seven_b_prospective.combinations.fresh_vs_archived_control.archived.great += 1;
    badCtrlSwap.wave_seven_b_prospective.combinations.fresh_vs_archived_control.archived.dull -= 1;
    expect(loadCombinationsStudy(badCtrlSwap)).toBeNull();

    const badDiscoverSwap = cloneRaw();
    badDiscoverSwap.wave_seven_b_prospective.discover.fresh_vs_archived.fresh.great -= 1;
    badDiscoverSwap.wave_seven_b_prospective.discover.fresh_vs_archived.fresh.dull += 1;
    badDiscoverSwap.wave_seven_b_prospective.discover.fresh_vs_archived.archived.great += 1;
    badDiscoverSwap.wave_seven_b_prospective.discover.fresh_vs_archived.archived.dull -= 1;
    expect(loadCombinationsStudy(badDiscoverSwap)).toBeNull();

    const badCum = cloneRaw();
    badCum.wave_seven_b_prospective.cumulative_cards = 700;
    expect(loadCombinationsStudy(badCum)).toBeNull();

    // Alternative model_trio outcomes must be rejected (pinned to 1/0/0/1).
    const badTrioGreat = cloneRaw();
    badTrioGreat.wave_seven_b_prospective.combinations.groups.model_trio = { total: 1, great: 1, keep: 0, dull: 0 };
    expect(loadCombinationsStudy(badTrioGreat)).toBeNull();

    const badTrioKeep = cloneRaw();
    badTrioKeep.wave_seven_b_prospective.combinations.groups.model_trio = { total: 1, great: 0, keep: 1, dull: 0 };
    expect(loadCombinationsStudy(badTrioKeep)).toBeNull();

    // Mismatched exact-match counts must be rejected on both decks.
    for (const badDiscoverExact of [0, 11, 13]) {
      const copy = cloneRaw();
      copy.wave_seven_b_prospective.discover.ranking.exact_correct = badDiscoverExact;
      expect(loadCombinationsStudy(copy)).toBeNull();
    }
    for (const badComboExact of [0, 5, 7]) {
      const copy = cloneRaw();
      copy.wave_seven_b_prospective.combinations.ranking.exact_correct = badComboExact;
      expect(loadCombinationsStudy(copy)).toBeNull();
    }
  });

  it("rejects mutated Wave 7B cumulative count, Fisher p-values, AUCs, and Brier scores", () => {
    // Combined mutation reported by Checker must be rejected.
    const combined = cloneRaw();
    combined.wave_seven_b_prospective.combinations.ranking.rubric_auc_great_model = 1;
    combined.wave_seven_b_prospective.combinations.ranking.rubric_auc_great_all = 0;
    combined.wave_seven_b_prospective.discover.fisher_p.fresh_vs_random_playable = 0.001;
    combined.wave_seven_b_prospective.cumulative_cards = 751;
    expect(loadCombinationsStudy(combined)).toBeNull();

    // Cumulative count must be exactly 750.
    for (const badCumulative of [749, 751, 850]) {
      const copy = cloneRaw();
      copy.wave_seven_b_prospective.cumulative_cards = badCumulative;
      expect(loadCombinationsStudy(copy)).toBeNull();
    }

    // Discover Fisher p-values must match pinned readback.
    const badPlayableP = cloneRaw();
    badPlayableP.wave_seven_b_prospective.discover.fisher_p.fresh_vs_random_playable = 0.001;
    expect(loadCombinationsStudy(badPlayableP)).toBeNull();

    const badGreatP = cloneRaw();
    badGreatP.wave_seven_b_prospective.discover.fisher_p.fresh_vs_random_great = 0.277;
    expect(loadCombinationsStudy(badGreatP)).toBeNull();

    // Discover AUCs and Brier scores reject +0.001 shifts.
    const discoverRankingFields = [
      "auc_great_model",
      "auc_playable_model",
      "brier_great_model",
      "auc_great_all",
      "auc_playable_all",
      "brier_great_all",
    ] as const;
    for (const field of discoverRankingFields) {
      const copy = cloneRaw();
      copy.wave_seven_b_prospective.discover.ranking[field] = Number(
        (copy.wave_seven_b_prospective.discover.ranking[field] + 0.001).toFixed(3)
      );
      expect(loadCombinationsStudy(copy)).toBeNull();
    }

    // Combos AUCs and Brier scores reject +0.001 shifts.
    const comboRankingFields = [
      "rubric_auc_great_model",
      "rubric_auc_playable_model",
      "rubric_auc_great_all",
      "rubric_auc_playable_all",
      "brier_great_model",
      "brier_great_all",
    ] as const;
    for (const field of comboRankingFields) {
      const copy = cloneRaw();
      copy.wave_seven_b_prospective.combinations.ranking[field] = Number(
        (copy.wave_seven_b_prospective.combinations.ranking[field] + 0.001).toFixed(3)
      );
      expect(loadCombinationsStudy(copy)).toBeNull();
    }
  });
});
