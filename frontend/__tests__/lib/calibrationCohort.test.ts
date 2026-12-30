// L2-236 Item 0 — freeze the cohorts the calibration page actually renders.
//
// The page defaults to `price_moved !== false` and called that set "well-traded
// markets — where real trading moved the price". `price_moved` is a tri-state:
// on the frozen production payload below, 40,075 of the 389,385 rows that
// sentence described are sportsbook lines carrying no price-moved flag at all.
// The claim was false for 10.3% of its own cohort, and those rows were named
// nowhere — the activity section's two cards summed to 612,332 against a stated
// population of 652,407.
//
// So this suite freezes three things, in this order:
//
//   1. The PARTITION. moved + unchanged + not-applicable must reconcile to the
//      full population exactly, and the default cohort must be the two halves
//      it actually selects — never inferred from the label.
//   2. The COPY, per state: not-applicable present and absent, cohort on and
//      off. Every label names its predicate; none imports a liquidity claim the
//      predicate does not measure.
//   3. The DIRECTION grammar, across moved-worse, moved-better, tie, zero and
//      unavailable — the states that produced "0.6x more accurately calibrated"
//      beside cards reading 1.7pp and 1.0pp.
//
// Metrics are asserted against L2-231's native constants over the SAME bytes,
// computed here by an independent implementation of the page's aggregation
// rather than read back from `calibrationMath` — a shared bug would otherwise
// agree with itself.

import * as fs from "fs";
import * as path from "path";
import { describeCohort, partitionByActivity } from "@/lib/calibrationCohort";
import { describeActivityComparison, ece, mce } from "@/lib/calibrationMath";
import {
  PROD_BUCKETS,
  PROD_TOTAL_OUTCOMES,
  ProdFixtureBucket,
} from "./calibrationProdFixture";

// ---------------------------------------------------------------------------
// L2-231's frozen expectations, copied from
// `ios/Bain Luck/BainLuckTests/CalibrationAvailabilityTests.swift`. These are
// the numbers native ships against; web has to land on them or the two surfaces
// are describing different data while claiming the same population.
// ---------------------------------------------------------------------------
const PROD = {
  fullN: 652_407,
  movedN: 349_310,
  unchangedN: 263_022,
  notApplicableN: 40_075,
  /** moved + not-applicable — the default cohort. */
  cohortN: 389_385,
  cohortECE: 1.5425470934935861,
  cohortMCE: 1.45,
  allECE: 1.2614602541051827,
  allMCE: 1.24,
  movedECE: 1.716231141393032,
  unchangedECE: 1.0341499950574478,
  notApplicableECE: 0.28600873362445417,
  /** source -> (n, ece, mce) within the default cohort. */
  sourceRows: {
    kalshi: { n: 267_121, ece: 1.0553928743902576, mce: 1.1400000000000001 },
    polymarket: { n: 82_189, ece: 4.8175351932740389, mce: 4.29 },
    odds_api: { n: 14_960, ece: 1.3532018716577541, mce: 1.1199999999999999 },
    odds_api_spreads: { n: 12_410, ece: 0.64699435938759065, mce: 11.029999999999999 },
    odds_api_totals: { n: 12_705, ece: 1.1074065328610783, mce: 16.4375 },
  } as Record<string, { n: number; ece: number; mce: number }>,
};

/** Float sums differ by association order between languages; 1e-12 is exact enough. */
const TOL = 1e-12;

/**
 * The page's aggregation, reimplemented from its definition: sum `n`,
 * `winners` and `sum_prob` into `bucket_idx` bins, then difference the two
 * rates and round to the tenth the reader sees.
 */
function aggregate(
  buckets: ProdFixtureBucket[],
  filter?: (b: ProdFixtureBucket) => boolean
): Array<{ n: number; error: number }> {
  const bins = new Map<number, { n: number; winners: number; sumProb: number }>();
  for (const b of buckets) {
    if (filter && !filter(b)) continue;
    const bin = bins.get(b.bucket_idx) ?? { n: 0, winners: 0, sumProb: 0 };
    bin.n += b.n;
    bin.winners += b.winners;
    bin.sumProb += b.sum_prob;
    bins.set(b.bucket_idx, bin);
  }
  return [...bins.entries()]
    .sort((a, b) => a[0] - b[0])
    .map(([, bin]) => ({
      n: bin.n,
      error: Math.round((bin.winners / bin.n - bin.sumProb / bin.n) * 1000) / 10,
    }));
}

const totalN = (filter?: (b: ProdFixtureBucket) => boolean): number =>
  PROD_BUCKETS.filter((b) => !filter || filter(b)).reduce((s, b) => s + b.n, 0);

const inDefaultCohort = (b: ProdFixtureBucket) => b.price_moved !== false;

/** Every cohort-facing string the page renders, for a given state. */
const copyOf = (c: ReturnType<typeof describeCohort>): string[] => [
  c.headline,
  c.detail,
  c.toggleLabel,
  c.statDetail,
  c.heroClause,
  c.shortLabel,
  c.plainHeadlineScope,
  c.partitionNote ?? "",
];

/**
 * The cohort banner AS A READER SEES IT.
 *
 * #7330. `headline` and `detail` are two fields here and ONE sentence on the
 * page — `{cohort.headline} {cohort.detail}`, calibration/page.tsx. Every
 * assertion in this file was written per-field, so the page could print
 * "Showing traded markets (449,027) 449,027 traded outcomes (including 155,127
 * sportsbook lines)" with both halves green: the defect lived in the join and
 * nothing tested the join. Anything asserted about what the reader reads goes
 * through here, not through one field.
 *
 * Kept byte-identical to the JSX's own `{" "}` separator so a claim proved here
 * is a claim about the rendered string.
 */
const renderedLine = (c: ReturnType<typeof describeCohort>): string =>
  `${c.headline} ${c.detail}`;

/** The strings that carry the cohort's NAME, excluding the footnote that explains it. */
const labelsOf = (c: ReturnType<typeof describeCohort>): string[] => [
  c.headline,
  c.detail,
  c.toggleLabel,
  c.statDetail,
  c.heroClause,
  c.shortLabel,
  c.plainHeadlineScope,
];

// ===========================================================================
// 1. The partition
// ===========================================================================

describe("the activity partition reconciles to the population it claims", () => {
  const partition = partitionByActivity(PROD_BUCKETS);

  test("the frozen fixture is the payload L2-231 froze", () => {
    // If this drifts, every constant below is being graded against different
    // bytes than native's and "parity" means nothing.
    expect(PROD_TOTAL_OUTCOMES).toBe(PROD.fullN);
    expect(totalN()).toBe(PROD.fullN);
    expect(PROD_BUCKETS).toHaveLength(68);
  });

  test("price_moved is a TRI-state and all three sides are counted", () => {
    expect(partition.movedN).toBe(PROD.movedN);
    expect(partition.unchangedN).toBe(PROD.unchangedN);
    expect(partition.notApplicableN).toBe(PROD.notApplicableN);
  });

  test("moved + unchanged + not-applicable === the full population", () => {
    // The invariant the shipped surface violated: its two rendered cohorts summed
    // to 612,332 against a stated 652,407, and the 40,075-row gap had no label.
    const sum = partition.movedN + partition.unchangedN + partition.notApplicableN;
    expect(sum).toBe(PROD.fullN);
    expect(partition.movedN + partition.unchangedN).toBe(612_332);
    expect(describeCohort(partition, PROD.fullN, false).reconciles).toBe(true);
  });

  test("a payload whose parts do not add up says so instead of rendering anyway", () => {
    const copy = describeCohort(
      { movedN: 10, unchangedN: 10, notApplicableN: 0 },
      99,
      false
    );
    expect(copy.reconciles).toBe(false);
  });

  test("the default cohort is moved + not-applicable, never inferred from a label", () => {
    expect(totalN(inDefaultCohort)).toBe(PROD.cohortN);
    expect(partition.movedN + partition.notApplicableN).toBe(PROD.cohortN);
    expect(describeCohort(partition, PROD.fullN, false).cohortN).toBe(PROD.cohortN);
    expect(describeCohort(partition, PROD.fullN, true).cohortN).toBe(PROD.fullN);
  });

  test("the headline cohort and the comparison denominator are named separately", () => {
    // Item 0. The page leads with the cohort count and compares against the
    // full population; one number standing in for both is how a filtered view
    // gets read as the whole dataset.
    const c = describeCohort(partition, PROD.fullN, false);
    expect(c.cohortN).not.toBe(c.fullN);
    expect(c.heroClause).toContain("389,385");
    expect(c.heroClause).toContain("652,407");
    expect(c.statDetail).toContain("652,407");
  });

  test("an unreadable n contributes nothing rather than poisoning the partition", () => {
    // Gotcha #42 on the client: one bad row must not wipe the whole pass.
    const p = partitionByActivity([
      { price_moved: true, n: 5 },
      { price_moved: true, n: Number.NaN },
      { price_moved: false, n: 3 },
    ]);
    expect(p).toEqual({ movedN: 5, unchangedN: 3, notApplicableN: 0 });
  });

  test("absent price_moved counts as not-applicable, not as false", () => {
    // `undefined` reaches here from a lean payload; treating it as `false` would
    // move sportsbook rows into the excluded set and silently shrink the curve.
    const p = partitionByActivity([{ n: 7 }, { price_moved: null, n: 3 }]);
    expect(p).toEqual({ movedN: 0, unchangedN: 0, notApplicableN: 10 });
  });
});

// ===========================================================================
// 2. The copy
// ===========================================================================

describe("every cohort label names the predicate it actually selects", () => {
  const partition = partitionByActivity(PROD_BUCKETS);
  const dflt = describeCohort(partition, PROD.fullN, false);
  const all = describeCohort(partition, PROD.fullN, true);

  /** The page's own number formatting, so a rendered string is a rendered string. */
  const fmt = (n: number) => n.toLocaleString();

  /**
   * #7750 — every cohort the module can emit, including the edge partitions,
   * so a class assertion is a claim about the FUNCTION rather than about the
   * two states this block happens to name above.
   */
  const everyCohortState = [
    ["traded (the default view)", dflt],
    ["all", all],
    ["traded, no sportsbook rows",
      describeCohort({ movedN: 200, unchangedN: 100, notApplicableN: 0 }, 300, false)],
    ["all, no sportsbook rows",
      describeCohort({ movedN: 200, unchangedN: 100, notApplicableN: 0 }, 300, true)],
    ["traded, nothing excluded",
      describeCohort({ movedN: 200, unchangedN: 0, notApplicableN: 0 }, 200, false)],
  ] as const;

  test("the shipped false clause is gone, verbatim and by prefix", () => {
    expect(dflt.detail).not.toContain("where real trading moved the price");
    expect(dflt.headline).not.toContain("well-traded");
  });

  test("no label sells a liquidity claim the predicate does not measure", () => {
    // "well-traded" is about VOLUME; the predicate is about MOVEMENT, and a
    // market can trade heavily and close where it opened. That ban stands.
    //
    // ⚠️ `untraded` USED TO BE ON THIS LIST and was removed deliberately.
    // Alex, 2026-08-13 (UX-P075 item (a)), overrules L2-236's ban on the word
    // — later, and specific to this page and this word, so it governs (ruling
    // 055). The ban is replaced, not dropped: see the pairing test below, which
    // is strictly stronger. L2-236 was right that the word alone overclaims;
    // the repair is to make it impossible for the word to appear alone.
    const banned = /well[- ]traded|thinly[- ]traded|thin\b/i;
    for (const copy of [...copyOf(dflt), ...copyOf(all)]) {
      expect(copy).not.toMatch(banned);
    }
  });

  // D101 (Alex, Wed 2026-09-09 10:05am PT) — THE PAIRING INVARIANT IS RETIRED,
  // AND WHAT REPLACES IT IS NARROWER ON PURPOSE.
  //
  // Two tests stood here: "the short word NEVER travels without its proxy
  // footnote" and "no untraded cohort means no footnote". They pinned Alex's
  // 2026-08-14 instruction. Standing notice 34 (2026-09-08) pointed the other
  // way for that one sentence — ten lines of method prose in front of a phone
  // reader — and calibration/1063 asked him rather than picking a side. He
  // ruled DELETE, so the footnote and its pairing are gone.
  //
  // What is NOT gone is the thing the footnote was holding back. "Traded" and
  // "untraded" as the NAME of a cohort are the rename Alex ordered in August and
  // did not revisit; a label that says the markets were well traded, thinly
  // traded, actively traded, or that counts trades, is the proxy being upgraded
  // into a fact. That ban already existed one test above (L2-236's, kept when
  // the pairing replaced it) — this one widens it to the words the deleted
  // sentence was specifically qualifying, and, like its neighbour, is written
  // over the EMITTED strings so a future edit reds here rather than in the one
  // branch someone happened to change.
  test("no label upgrades the cohort NAME into a claim about trading activity", () => {
    const claims = /well[- ]traded|thinly[- ]traded|actively[- ]traded|heavily[- ]traded|trade count|trading volume|number of trades/i;
    for (const c of [dflt, all]) {
      // The cohort is still NAMED with the short word — this is not a word-ban,
      // and a change that quietly renamed the cohort to dodge the assertion
      // would fail here instead of passing silently.
      expect(labelsOf(c).some((l) => /untraded/i.test(l))).toBe(true);
      for (const copy of copyOf(c)) expect(copy).not.toMatch(claims);
    }
  });

  test("the deleted footnote's text is not re-emitted in the copy a reader lands on", () => {
    // A "fix" that moved the paragraph into `detail`, `heroClause` or the
    // toggle would satisfy every other assertion in this file and put the ten
    // lines straight back on the reader's screen.
    //
    // `partitionNote` is deliberately NOT in this set. It is a different string,
    // it renders inside the closed `The overall split` fold (#4340), and it is
    // one of the six blocks Alex left behind the tap — asserting its absence
    // here would be this test quietly overturning that.
    const footnoteFragments = [
      /shorthand for a price test/i,
      /not a trade count/i,
      /already excluded upstream/i,
      /untraded in the literal sense/i,
    ];
    const empty = describeCohort({ movedN: 200, unchangedN: 0, notApplicableN: 0 }, 200, false);
    for (const c of [dflt, all, empty]) {
      for (const copy of labelsOf(c)) {
        for (const fragment of footnoteFragments) expect(copy).not.toMatch(fragment);
      }
    }
  });

  test("no label claims trading CAUSED a calibration difference", () => {
    const causal = /more accurately calibrated|dramatically better|because .*trading/i;
    for (const copy of [...copyOf(dflt), ...copyOf(all)]) {
      expect(copy).not.toMatch(causal);
    }
  });

  // REWRITTEN, not added — UX-P080 item 3 (Alex round 2), recorded as a
  // deliberate contract change rather than silenced. The old assertions pinned
  // "Showing traded markets, plus sportsbook lines" and "…where that test
  // doesn't apply", which is exactly the copy the ruling removes: sportsbook
  // lines are traded BY CONSTRUCTION (a book moves its line with money), so
  // they are part of the traded cohort, not an appendix to it.
  // #7330 re-pointed the `detail` assertion. "ONE traded number" is what this
  // test is named for and it was only ever true per-field: the headline printed
  // the count and `detail` printed it AGAIN, one space later in the same
  // rendered sentence. The requirement — the sportsbook rows named as a SUBSET
  // of the traded cohort — is unchanged and is now carried by "Of those".
  test("the default cohort is ONE traded number, with the sportsbook subset named", () => {
    expect(dflt.headline).toBe("Showing traded outcomes (389,385)");
    expect(dflt.detail).toContain("Of those, 40,075 are sportsbook lines.");
    expect(dflt.shortLabel).toBe("Traded");
  });

  // #7330 — THE GUARD FOR THE CLASS, written over the join.
  //
  // Every other assertion in this describe block reads one field. The banner is
  // two fields rendered as one sentence, so a count can be printed twice with
  // every per-field assertion green — which is exactly what shipped, in the
  // default view, the one a reader lands on without touching the toggle.
  //
  // Stated as "each count appears once in the line" rather than "detail must
  // not start with the count", because the second phrasing pins today's wording
  // and says nothing about the next clause someone adds to either half.
  const countsIn = (line: string): string[] =>
    line.match(/\b\d{1,3}(?:,\d{3})+\b|\b\d+\b/g) ?? [];

  test("no count is printed twice in the banner a reader actually reads", () => {
    const states = [
      ["traded (the default view)", dflt],
      ["all markets", all],
      ["traded, no sportsbook rows",
        describeCohort({ movedN: 200, unchangedN: 100, notApplicableN: 0 }, 300, false)],
      ["all markets, no sportsbook rows",
        describeCohort({ movedN: 200, unchangedN: 100, notApplicableN: 0 }, 300, true)],
      ["traded, nothing excluded",
        describeCohort({ movedN: 200, unchangedN: 0, notApplicableN: 0 }, 200, false)],
    ] as const;

    for (const [name, c] of states) {
      const line = renderedLine(c);
      const counts = countsIn(line);
      const repeated = counts.filter((n, i) => counts.indexOf(n) !== i);
      expect({ state: name, repeated, line }).toEqual({
        state: name,
        repeated: [],
        line,
      });
    }
  });

  test("the banner's counts are the partition's, each named once", () => {
    // The positive half: dropping the restatement must not drop a FACT. All
    // three numbers the default banner is responsible for are still on screen.
    const line = renderedLine(dflt);
    expect(line).toBe(
      "Showing traded outcomes (389,385) Of those, 40,075 are sportsbook lines. " +
        "Excluded: 263,022 untraded outcomes, whose probability never moved off its opening line."
    );
    for (const n of ["389,385", "40,075", "263,022"]) {
      expect(line.split(n)).toHaveLength(2); // present, exactly once
    }
  });

  test("the dissolved third category is gone from EVERY emitted label", () => {
    // Written over the emitted STRINGS, not over the branch that produced them
    // — the lesson this module already carries twice (the proxy-footnote
    // pairing). A future edit that reintroduces the apology anywhere in the
    // copy reds here, not only in the one sentence changed today.
    for (const label of [dflt.headline, dflt.detail, dflt.shortLabel,
                         dflt.statDetail, dflt.heroClause, dflt.partitionNote ?? "",
                         dflt.plainHeadlineScope, all.plainHeadlineScope,
                         all.headline, all.detail]) {
      expect(label).not.toContain("doesn't apply");
      expect(label).not.toContain("not applicable");
      expect(label).not.toContain("neither cohort");
    }
  });

  // =========================================================================
  // #7750 — THE UNIT IS THE OUTCOME, AND `shortLabel` IS THE ADJECTIVE SLOT.
  //
  // What shipped: "Showing traded markets (449,027)", where 449,027 is a count
  // of OUTCOMES. Four things on one screen counted that same population and the
  // headline was the only one out of step — its own excluded clause one space
  // later ("Excluded: 298,001 untraded OUTCOMES"), the source table's OUTCOMES
  // column, and the RESOLVED OUTCOMES hero card. A market resolves into many
  // outcomes, so this is not a loose synonym: it is a different, much smaller
  // quantity printed on the page whose only job is credibility.
  //
  // Pinning the three corrected literals would prove nothing the day a fourth
  // cohort is added, so both halves are written over the EMITTED strings — the
  // shape this file's own D101 note argues for.
  // =========================================================================

  /** Mirrors the noun the consumers supply, byte-for-byte with page.tsx. */
  const asConsumersRenderIt = (c: ReturnType<typeof describeCohort>): string[] => [
    // page.tsx:2048, the chart caption
    `${c.shortLabel} (${fmt(c.cohortN)} outcomes).`,
    // page.tsx:2056, the chart series label
    `${c.shortLabel} (${fmt(c.cohortN)})`,
    // page.tsx:159, the cohort chip (uppercased by CSS)
    c.shortLabel,
  ];

  test("no cohort string pairs a count with the market noun", () => {
    // Scoped to strings that CARRY A NUMBER. `plainHeadlineScope` ("Across
    // every market we track") describes which markets we source from and
    // counts nothing, so it is properly exempt — a blanket ban on the word
    // would over-fire on the one place it is true.
    for (const [name, c] of everyCohortState) {
      for (const label of copyOf(c)) {
        if (!/\d/.test(label)) continue;
        expect(`${name}: ${label}`).not.toMatch(/\bmarkets?\b/i);
      }
    }
  });

  test("shortLabel is an adjective, so no consumer can print a doubled noun", () => {
    // "All markets" was a complete noun phrase in a slot whose consumers append
    // their own noun, which is why it rendered "All markets (747,028
    // outcomes)". Spelling it "All outcomes" would have produced "All outcomes
    // (747,028 outcomes)"; the slot has to stay adjectival for BOTH consumers
    // to read, and then the next cohort added here is correct for free.
    for (const [name, c] of everyCohortState) {
      expect(`${name}: ${c.shortLabel}`).not.toMatch(/\b(markets?|outcomes?)\b/i);
      for (const rendered of asConsumersRenderIt(c)) {
        // No rendered consumer string names two units over one number.
        expect(`${name}: ${rendered}`).not.toMatch(/\bmarkets?\b/i);
        expect((rendered.match(/\boutcomes\b/gi) ?? []).length).toBeLessThanOrEqual(1);
      }
    }
  });

  test("the headline counts the same unit its own excluded clause does", () => {
    // The two halves are rendered as ONE sentence (#7330's `renderedLine`), so
    // this is the noun disagreement exactly as a reader meets it.
    const line = renderedLine(dflt);
    expect(line).toContain("untraded outcomes");
    expect(line).toMatch(/Showing traded outcomes \(/);
    expect(line).not.toMatch(/\bmarkets?\b/i);
  });

  // D101 — WHERE UX-P080 ITEM 3's REQUIREMENT WENT.
  //
  // This test asserted "with the definition in the footnote" (Alex, UX-P080
  // round 2): the GROUND for counting sportsbook lines as traded — "a
  // sportsbook moves its line with money" — had to be on the page, or a reader
  // is told the rows count and never told why. It read that ground off
  // `proxyFootnote`, which D101 deletes.
  //
  // The requirement is not dropped, it moved: `partitionNote` states the same
  // ground, and #4340 renders that note inside the closed "The overall split"
  // fold — one tap down, which is exactly where Alex's 10:05am ruling left the
  // other six blocks of this class. So the assertion is re-pointed rather than
  // deleted, and it still fails if the ground disappears from the page.
  test("the ground for counting sportsbook lines as traded survives the deletion", () => {
    expect(dflt.partitionNote).toContain("a sportsbook moves its line with money");
    expect(dflt.partitionNote).toContain("count as traded");
    // And the rows themselves are still named and counted in the copy a reader
    // lands on, with no tap required.
    //
    // #7330: the traded count is read off the RENDERED LINE rather than off
    // `detail`, because that is where the requirement actually lives — "no tap
    // required" is a claim about what is on screen, and the headline is on
    // screen, one space earlier. Asserting it on `detail` specifically is what
    // pinned the count into both halves.
    expect(dflt.detail).toContain("40,075 are sportsbook lines");
    expect(renderedLine(dflt)).toContain("389,385");
  });

  test("the excluded side is described by what it is, with its count", () => {
    // The count and the predicate both survive the rename — the short word is
    // ADDED in front of the description, it does not replace it.
    expect(dflt.detail).toContain(
      "Excluded: 263,022 untraded outcomes, whose probability never moved off its opening line."
    );
    expect(dflt.toggleLabel).toBe("Include untraded (+263,022)");
  });

  test("the all-markets view publishes the whole partition", () => {
    expect(all.headline).toBe("Showing all outcomes (652,407)");
    expect(all.detail).toBe(
      "389,385 traded (including 40,075 sportsbook lines) · 263,022 untraded."
    );
    expect(all.toggleLabel).toBe("Exclude untraded");
  });

  test("the activity note reconciles the two cards to the page total", () => {
    // Identical arithmetic, and identical shape, to native's partition note.
    expect(dflt.partitionNote).toBe(
      "Sportsbook lines (40,075 outcomes) carry no probability-moved flag and need none — " +
        // CERT-2290: was "a book"; notice 33 bans the word in any number.
        "a sportsbook moves its line with money — so they count as traded: " +
        "349,310 probability-moved + 40,075 sportsbook = 389,385 traded, plus " +
        "263,022 untraded = 652,407 resolved outcomes."
    );
    expect(all.partitionNote).toBe(dflt.partitionNote);
  });

  test("with no sportsbook rows the plain trading claim is measured, so it stands", () => {
    // A caveat that appears on payloads it does not describe is noise. Here the
    // cohort IS exactly `price_moved === true`, so saying so is accurate.
    const c = describeCohort({ movedN: 200, unchangedN: 100, notApplicableN: 0 }, 300, false);
    expect(c.headline).toBe("Showing traded outcomes (200)");
    expect(c.detail).toBe(
      "Every traded outcome. " +
        "Excluded: 100 untraded outcomes, whose probability never moved off its opening line."
    );
    expect(c.partitionNote).toBeNull();
    expect(c.shortLabel).toBe("Traded");
  });

  test("with no sportsbook rows the all-markets partition drops the third term", () => {
    const c = describeCohort({ movedN: 200, unchangedN: 100, notApplicableN: 0 }, 300, true);
    expect(c.detail).toBe("200 traded · 100 untraded.");
    expect(c.partitionNote).toBeNull();
  });

  test("counts are formatted for a reader in every state", () => {
    for (const copy of [...copyOf(dflt), ...copyOf(all)]) {
      expect(copy).not.toMatch(/\b\d{4,}\b/); // no unseparated 349310
    }
  });

  test("the cohort publishes a machine-readable key, not just prose", () => {
    expect(dflt.key).toBe("excluding_never_moved");
    expect(all.key).toBe("all");
  });

  // #7202 — the scope phrase over the ECE figure.
  //
  // "every market we track" is a claim about the DENOMINATOR, so it is true in
  // exactly the states where the cohort is the whole population and false in
  // the one where it is not. Asserted as emitted strings in all three states,
  // not as a branch: the default cohort dropped 298,001 of 747,028 outcomes in
  // production while saying "every".
  test("the default cohort says traded, because it is not every market", () => {
    expect(dflt.plainHeadlineScope).toBe("Across every traded market we track");
    expect(dflt.cohortN).toBeLessThan(dflt.fullN);
  });

  test("with the untraded rows toggled in, the unqualified claim is restored", () => {
    expect(all.plainHeadlineScope).toBe("Across every market we track");
    expect(all.cohortN).toBe(all.fullN);
  });

  test("a payload that excludes nothing earns no qualifier", () => {
    // Nothing is set aside, so "traded" would narrow a sentence that is
    // already true of the whole population — the rule `excluded` follows.
    const c = describeCohort({ movedN: 300, unchangedN: 0, notApplicableN: 0 }, 300, false);
    expect(c.plainHeadlineScope).toBe("Across every market we track");
  });
});

// ===========================================================================
// 3. The direction grammar
// ===========================================================================

// #6176 (Alex, 2026-09-14) retitled this block. It used to assert that the
// section stated the observed ordering; the ordering is withdrawn, so every
// assertion that demanded it now forbids it. The cohort NOUNS are untouched —
// Alex refused the rename as the fix — so this suite still pins "traded" and
// "untraded" everywhere else, and only the CLAIM moves.
describe("the activity comparison states both figures and ranks neither", () => {
  test("production: moved 1.7pp vs unchanged 1.0pp states both and ranks neither", () => {
    const a = describeActivityComparison(
      { ece: PROD.movedECE, n: PROD.movedN },
      { ece: PROD.unchangedECE, n: PROD.unchangedN }
    );
    // The ordering survives as a machine fact for the audit rail...
    expect(a.direction).toBe("moved_higher");
    expect(a.movedText).toBe("1.7");
    expect(a.unchangedText).toBe("1.0");
    // ...and reaches the reader in neither prose nor ratio.
    expect("ratioText" in a).toBe(false);
    expect(a.sentence).not.toMatch(/carries the higher|carries the lower/);
    expect(a.sentence).toContain("1.7pp");
    expect(a.sentence).toContain("1.0pp");
    expect(a.sentence).toMatch(/different sets of outcomes/);
    // The shipped bug, in one line: 1.0/1.7 = 0.6 printed as "more accurately".
    expect(a.sentence).not.toMatch(/more accurately calibrated/i);
    expect(a.sentence).not.toContain("0.6x");
  });

  test("the reversed ordering names no cohort either", () => {
    const a = describeActivityComparison({ ece: 1.0, n: 10 }, { ece: 1.7, n: 10 });
    expect(a.direction).toBe("unchanged_higher");
    expect(a.sentence).not.toMatch(/carries the higher|carries the lower/);
    expect(a.sentence).not.toMatch(/\buntraded cohort\b/);
  });

  test("a tie is not singled out as a finding either", () => {
    const a = describeActivityComparison({ ece: 1.04, n: 10 }, { ece: 1.02, n: 10 });
    expect(a.direction).toBe("tied");
    // "effectively the same calibration error" was itself a conclusion drawn
    // from a cross-cohort comparison — a weaker one, but the same shape.
    expect(a.sentence).not.toMatch(/effectively the same/);
    expect(a.sentence).toContain("1.0pp");
  });

  test("a zero side divides by nothing, because nothing is divided", () => {
    const a = describeActivityComparison({ ece: 1.2, n: 10 }, { ece: 0.04, n: 10 });
    expect(a.direction).toBe("moved_higher");
    expect(a.sentence).not.toContain("Infinity");
    expect(a.sentence).not.toContain("NaN");
    expect(a.sentence).toContain("0.0pp");
  });

  test.each([
    ["an empty cohort", { ece: 1.2, n: 0 }, { ece: 1.0, n: 10 }],
    ["a missing metric", { ece: null, n: 10 }, { ece: 1.0, n: 10 }],
    ["NaN", { ece: Number.NaN, n: 10 }, { ece: 1.0, n: 10 }],
    ["Infinity", { ece: 1.0, n: 10 }, { ece: Number.POSITIVE_INFINITY, n: 10 }],
  ])("%s renders no comparison at all", (_name, moved, unchanged) => {
    const a = describeActivityComparison(moved, unchanged);
    expect(a.direction).toBe("unknown");
    expect(a.sentence).toBeNull();
  });
});

// ===========================================================================
// 4. Parity with L2-231's native constants, on the same bytes
// ===========================================================================

describe("web lands on the numbers native ships against", () => {
  test("the default cohort's ECE and MCE match", () => {
    const agg = aggregate(PROD_BUCKETS, inDefaultCohort);
    expect(ece(agg)).toBeCloseTo(PROD.cohortECE, 12);
    expect(mce(agg)).toBeCloseTo(PROD.cohortMCE, 12);
  });

  test("the all-markets cohort's ECE and MCE match", () => {
    const agg = aggregate(PROD_BUCKETS);
    expect(ece(agg)).toBeCloseTo(PROD.allECE, 12);
    expect(mce(agg)).toBeCloseTo(PROD.allMCE, 12);
  });

  test("each activity cohort's ECE matches, including the unlabelled third", () => {
    expect(ece(aggregate(PROD_BUCKETS, (b) => b.price_moved === true)))
      .toBeCloseTo(PROD.movedECE, 12);
    expect(ece(aggregate(PROD_BUCKETS, (b) => b.price_moved === false)))
      .toBeCloseTo(PROD.unchangedECE, 12);
    // The rows that had no name. They are the best-calibrated cohort on this
    // payload, which is the other reason folding them in silently was wrong.
    expect(ece(aggregate(PROD_BUCKETS, (b) => b.price_moved == null)))
      .toBeCloseTo(PROD.notApplicableECE, 12);
  });

  test("every per-source row inside the cohort matches, and they sum to it", () => {
    let sum = 0;
    for (const [source, expected] of Object.entries(PROD.sourceRows)) {
      const f = (b: ProdFixtureBucket) => b.source === source && inDefaultCohort(b);
      const agg = aggregate(PROD_BUCKETS, f);
      expect(totalN(f)).toBe(expected.n);
      expect(ece(agg)).toBeCloseTo(expected.ece, 12);
      expect(mce(agg)).toBeCloseTo(expected.mce, 12);
      sum += expected.n;
    }
    // Rows are the cohort's, so they add up to the cohort — not the total.
    expect(sum).toBe(PROD.cohortN);
    expect(sum).not.toBe(PROD.fullN);
  });

  test("Math.abs is real: no cohort's ECE is negative or non-finite", () => {
    for (const f of [
      undefined,
      inDefaultCohort,
      (b: ProdFixtureBucket) => b.price_moved === true,
      (b: ProdFixtureBucket) => b.price_moved === false,
      (b: ProdFixtureBucket) => b.price_moved == null,
    ]) {
      const v = ece(aggregate(PROD_BUCKETS, f));
      expect(Number.isFinite(v)).toBe(true);
      expect(v).toBeGreaterThanOrEqual(0);
    }
  });
});

// ===========================================================================
// 5. The page consumes this module — the copy cannot regrow beside it
// ===========================================================================

describe("the calibration page renders these strings and not its own", () => {
  const SOURCE: string = fs.readFileSync(
    path.join(__dirname, "..", "..", "app", "calibration", "page.tsx"),
    "utf8"
  );
  /** Comments explain the retired claim on purpose; only rendered copy counts. */
  const RENDERED: string = SOURCE.replace(/\/\*[\s\S]*?\*\//g, "").replace(/^\s*\/\/.*$/gm, "");

  test("it imports the cohort copy rather than writing it inline", () => {
    expect(SOURCE).toContain('from "@/lib/calibrationCohort"');
    expect(SOURCE).toContain("describeCohort(");
    expect(SOURCE).toContain("partitionByActivity(");
  });

  test("the false clause is not rendered anywhere on the page", () => {
    expect(RENDERED).not.toContain("where real trading moved the price");
    expect(RENDERED).not.toMatch(/well[- ]traded/i);
    expect(RENDERED).not.toMatch(/thinly[- ]traded|thin\/untraded/i);
    // #7341 — the same claim, one verb over. This test banned three LITERAL
    // phrases, and the methodology card said "where real trading OCCURRED" for
    // months underneath all three of them. Added here rather than only in the
    // card-scoped test below, because the lesson is that the claim travels and
    // the spelling does not.
    expect(RENDERED).not.toMatch(/real trading (occurred|happened|took place)/i);
  });

  // =========================================================================
  // #7341 — THE "What's included?" CARD CANNOT DENY THE ASYMMETRY BELOW IT
  // =========================================================================
  //
  // The card used to close on "We only include markets where real trading
  // occurred — outcomes with zero bids or no trading volume are excluded". The
  // never-traded filter is asymmetric: Kalshi drops every never-traded outcome,
  // Polymarket only those inside its 0.45–0.55 placeholder band. So the page
  // published `exclusion_symmetry.poly_never_traded_in_curve` (19,805 on the
  // 2026-09-19 payload) — outcomes with no bid and no trade in any snapshot,
  // counted anyway — four blocks under a card that said there were none.
  //
  // This is scoped to the card because that is where the universal claim lives;
  // "Kalshi excludes EVERY never-traded outcome" is TRUE and must keep passing,
  // which a page-wide ban on that shape would break. The three bans below were
  // each checked to fire on the pre-fix text and to read zero on the fixed one,
  // and the positive assertion was checked in both directions too — otherwise
  // this is a test that would pass on the defect it is named for.
  test("the 'What's included?' card states the never-traded asymmetry rather than denying it (#7341)", () => {
    const match = RENDERED.match(/What&rsquo;s included\?<\/strong>([\s\S]*?)<\/li>/);
    // A null match — or a window that lost the sentence this test is about —
    // makes every assertion below vacuously true. Pin the window first.
    expect(match).not.toBeNull();
    const card = match![1];
    expect(card).toContain("resolved outcomes");
    expect(card.length).toBeGreaterThan(300);

    // The CLAIM, in the shapes it can take — not one spelling of it.
    expect(card).not.toMatch(/only include\w*\s*(markets|outcomes)?[^.]*\btrad/i);
    expect(card).not.toMatch(/real trading (occurred|happened|took place)/i);
    expect(card).not.toMatch(/no trading volume are excluded/i);

    // And the repair: the card names the asymmetry it used to deny. Without
    // this, deleting the sentence outright would pass the bans above.
    // #8955 -> #14805: "stand-in price" became "stand-in probability" — same
    // asymmetry in reader-facing probability words.
    expect(card).toMatch(/near its 50% stand-in probability/i);
    expect(card).toMatch(/still counted/i);
    expect(card).not.toMatch(/stand-in price/i);
    expect(card).not.toMatch(/A price without participants/i);
    expect(SOURCE).not.toMatch(/stand-in price/i);
    expect(SOURCE).not.toMatch(/priced away from 50%/i);

    // Keyed on the asymmetry being LIVE. While the page publishes the residual
    // count, the card above it cannot claim the opposite. If the asymmetry is
    // ever actually closed and that block goes with it, this guard is revisited
    // alongside it rather than quietly passing on a page that no longer has the
    // problem — so assert the link instead of assuming it.
    expect(SOURCE).toContain("exclusion_symmetry.poly_never_traded_in_curve");
  });

  test("the activity partition note reaches the DOM under its own hook", () => {
    expect(SOURCE).toContain('data-testid="calibration-activity-partition"');
  });

  // #7202 — THE PLAIN HEADLINE'S SCOPE.
  //
  // The sentence that prints the cohort's ECE hard-coded "Across every market
  // we track" while drawing from 449,027 of 747,028 outcomes. The number was
  // right (0.91pp → "0.9"); the population named over it was not (the whole
  // set reads 0.68pp → "0.7"). Guarded here, on the page's rendered source,
  // because the defect was a literal in this file and nothing in the module
  // could see it.
  test("the page does not write its own scope claim over the cohort figure", () => {
    expect(RENDERED).not.toContain("Across every market we track");
    expect(RENDERED).not.toContain("Across every traded market we track");
    expect(RENDERED).toContain("plainHeadlineScope");
  });

  test("the headline publishes the population its figure came from", () => {
    const i = SOURCE.indexOf('data-testid="calibration-plain-headline"');
    expect(i).toBeGreaterThan(-1);
    const block = SOURCE.slice(i, i + 400);
    expect(block).toContain("data-plain-ece=");
    // Without the n beside it, a probe reads an error figure and cannot tell
    // which of the two populations produced it — the ambiguity this fixes.
    expect(block).toContain("data-plain-ece-n=");
  });

  test("the toggle publishes the partition as data, not only as prose", () => {
    const i = SOURCE.indexOf('data-testid="calibration-cohort-toggle"');
    expect(i).toBeGreaterThan(-1);
    const block = SOURCE.slice(i, i + 400);
    expect(block).toContain("data-cohort-key=");
    expect(block).toContain("data-moved-n=");
    expect(block).toContain("data-unchanged-n=");
    expect(block).toContain("data-not-applicable-n=");
  });
});

// ===========================================================================
// #7496 — the population these strings compare against is MEASURED, not total
// ===========================================================================
//
// The hero read:
//
//   We analyzed 449,027 resolved predictions — every outcome except the
//   298,001 untraded ones, whose price never moved off its opening line
//   (747,028 in total) across Kalshi, Polymarket, and sportsbook odds.
//
// and the RESOLVED OUTCOMES card under it read "excludes 298,001 untraded ·
// 747,028 total". Two completeness claims over `fullN`, in the first sentence
// and the first card, both contradicted nine screens below by the page's own
// "What's included?" bullet: "that published total is lower than the raw
// resolved-outcome count because we exclude markets that can't form an honest
// prediction". The eight folded rules alone set aside 147,721 outcomes.
//
// The arithmetic was never wrong — 449,027 + 298,001 = 747,028 exactly — so
// every count assertion in this file passed on the defect. What was wrong was
// one word over the number, which is why this guard reads the emitted STRINGS
// and bans the claim rather than checking any figure.
describe("no reader string calls the measured population the total (#7496)", () => {
  const partition = partitionByActivity(PROD_BUCKETS);
  const dflt = describeCohort(partition, PROD.fullN, false);
  const all = describeCohort(partition, PROD.fullN, true);

  /** The two strings that print `fullN` beside the cohort count. */
  const populationStrings = (c: ReturnType<typeof describeCohort>): string[] => [
    c.heroClause,
    c.statDetail,
  ];

  /**
   * Phrases that assert the curve holds everything.
   *
   * "in all" is deliberately NOT here: it is banned only unqualified, which the
   * scope assertion below covers, and banning it outright would forbid the
   * phrase that fixed this ("747,028 measured in all").
   */
  const TOTALITY_CLAIMS: ReadonlyArray<[RegExp, string]> = [
    [/\bin total\b/i, '"in total"'],
    [/\btotals?\b/i, 'the bare word "total"'],
    [/\ball outcomes\b/i, '"all outcomes"'],
    [/\bevery outcome except\b/i, '"every outcome except" — names one cut as the only cut'],
    [/\bevery resolved outcome\b/i, '"every resolved outcome"'],
  ];

  test.each([
    ["traded", () => dflt],
    ["all markets", () => all],
  ])("the %s cohort claims no completeness over fullN", (_name, get) => {
    for (const s of populationStrings(get())) {
      for (const [claim, why] of TOTALITY_CLAIMS) {
        expect({ string: s, banned: why }).toEqual({
          string: expect.not.stringMatching(claim),
          banned: why,
        });
      }
    }
  });

  test("every string that prints fullN as a DENOMINATOR scopes it", () => {
    // Deleting the banned word without scoping the number — "(747,028)" —
    // passes the bans above and is the same claim by omission.
    const denominators = [dflt.heroClause, dflt.statDetail, all.statDetail];
    // All three print it today; a state that stops printing it is a different
    // defect, so fail rather than pass vacuously.
    expect(denominators.filter(s => s.includes("652,407"))).toHaveLength(3);
    for (const s of denominators) expect(s).toMatch(/measured/i);
  });

  test("the all-markets hero is the one place fullN needs no scope", () => {
    // There it is the COHORT, not the denominator: "We analyzed 652,407
    // resolved predictions across …" claims nothing about what was left out,
    // and adding "measured" would be noise rather than honesty. Pinned so the
    // rule above is read as "scope a denominator", never as "say measured
    // everywhere".
    expect(all.heroClause).toBe("652,407 resolved predictions");
  });

  test("the scoping word survives being read on its own, beside the number", () => {
    // A reader skims the parenthetical alone. "(652,407 in all)" read out of
    // its sentence is the claim again, with the qualifier out of sight — so the
    // scope has to sit inside the parenthesis, not upstream of it.
    const paren = dflt.heroClause.match(/\(([^)]*652,407[^)]*)\)/);
    expect(paren).not.toBeNull();
    expect(paren![1]).toMatch(/measured/i);
  });

  test("the page's own Population line does not regrow the word beside fullN", () => {
    // `Show the math` → "Population: 449,027 resolved outcomes of 747,028
    // total" is a literal in page.tsx, one tap down, printing the same two
    // numbers as the hero this module owns. The module's guards cannot see it,
    // which is exactly how it survived the hero fix long enough to need its own
    // assertion. Comments are stripped: this file explains the retired claim on
    // purpose.
    const SOURCE = fs.readFileSync(
      path.join(__dirname, "..", "..", "app", "calibration", "page.tsx"),
      "utf8"
    );
    const RENDERED = SOURCE.replace(/\/\*[\s\S]*?\*\//g, "").replace(/^\s*\/\/.*$/gm, "");
    const i = RENDERED.indexOf("Population: <span");
    expect(i).toBeGreaterThan(-1);
    const line = RENDERED.slice(i, i + 400);
    expect(line).toContain("{fullN.toLocaleString()}");
    expect(line).toMatch(/measured/);
    expect(line).not.toMatch(/<\/span>\s*total/);
  });

  test("the counts and the untraded predicate survive the rewording", () => {
    // The fix is one word over the numbers; losing a number to it would be a
    // worse page than the one it repairs.
    expect(dflt.heroClause).toContain("389,385");
    expect(dflt.heroClause).toContain("263,022");
    expect(dflt.heroClause).toContain("652,407");
    expect(dflt.heroClause).toContain("whose probability never moved off its opening line");
    expect(dflt.statDetail).toContain("263,022");
    expect(all.statDetail).toContain("652,407");
  });

  test("a payload with nothing untraded still says nothing about a total", () => {
    // The `unchangedN === 0` branch takes a different string in both fields,
    // and it carried "all outcomes · N total" too.
    const c = describeCohort({ movedN: 200, unchangedN: 0, notApplicableN: 0 }, 200, false);
    for (const [claim] of TOTALITY_CLAIMS) {
      expect(c.statDetail).not.toMatch(claim);
      expect(c.heroClause).not.toMatch(claim);
    }
    expect(c.statDetail).toMatch(/measured/i);
  });
});
