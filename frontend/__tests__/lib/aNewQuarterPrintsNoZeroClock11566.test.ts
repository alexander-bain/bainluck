/**
 * #11566 — A QUARTER THAT HAS JUST STARTED DOES NOT PRINT THE LAST QUARTER'S 0.0.
 *
 * ═══ WHAT A READER SAW ═══
 *
 * Knicks @ Celtics (event 15195972), a game page left open with no refresh,
 * 390px, 2026-10-23 23:48:19Z: the header read `0.0 - 2nd Quarter` at 26–27, as
 * the second quarter began. To a reader that says the second quarter is over.
 * A fresh load of the NBA list 54 seconds later read `10:33 - 2nd Quarter`.
 *
 * ═══ WHAT THIS GUARDS, AND WHAT IT DOES NOT ═══
 *
 * The header already leaves off a SEPARATE clock that is older than its period
 * (`restingGameClock`'s `clockIsCurrent`). A period that itself reads
 * `0.0 - 2nd Quarter` still passed through `trustedLiveClock` untouched, on
 * every surface that prints a live label. Section A pins the label; section B
 * the open page's own selector; section C everything that must not move.
 *
 * It does NOT establish where the pair came from (a pushed update, or page
 * state left over when only the period changed). That needs a read through an
 * NBA quarter break on production, and #11566 stays open for it.
 *
 * ═══ RED-FIRST ═══
 *
 * On the parent every arm of A and B is red by return value (the period comes
 * back as `0.0 - 2nd Quarter`), and every arm of C is green.
 *
 * Pure strings and fixed stamps: nothing here reads the clock (gotcha #44).
 */

import { formatLiveClockLabel, trustedLiveClock } from "@/lib/gameTimeLabel";
import { formatPeriod, restingGameClock } from "@/lib/restingGameClock";

const NBA = "basketball_nba";

/** The pair the open page printed: the period spells the zero, the clock repeats it. */
const SPECIMEN = { period: "0.0 - 2nd Quarter", clock: "0.0" };

describe("A · THE SHIP — a zero clock leading a period is not printed", () => {
  test("the specimen prints the quarter alone", () => {
    expect(trustedLiveClock(SPECIMEN.period, SPECIMEN.clock, NBA)).toEqual({
      period: "2nd Quarter",
      gameClock: "",
    });
  });

  test("on each surface's own composition, with and without a separate clock", () => {
    const labels = [
      formatLiveClockLabel(SPECIMEN.period, SPECIMEN.clock, " · "), // game page, no chart point
      formatLiveClockLabel(SPECIMEN.period, SPECIMEN.clock), // Sports tab, search chip
      formatLiveClockLabel(SPECIMEN.period, null), // Discover card
      formatLiveClockLabel(SPECIMEN.period, null, " ", NBA), // a served `live_clock`
    ];
    for (const label of labels) {
      expect(label).toBe("2nd Quarter");
      expect(label).not.toContain("0.0");
    }
  });

  /**
   * The same pair in each spelling a composer writes: basketball's tenths,
   * football's and hockey's `0:00`, a half, an overtime. These rows are built
   * from the stored `<clock> - <label>` format, not captured; the specimen
   * above is the one a reader reported.
   */
  test.each([
    ["0.0 - 1st Quarter", "0.0", "1st Quarter"],
    ["0.0 - 2nd Half", "0.0", "2nd Half"],
    ["0:00 - 3rd Quarter", "0:00", "3rd Quarter"],
    ["0:00 - 2nd Period", "0:00", "2nd Period"],
    ["00:00 - OT", "00:00", "OT"],
    ["  0.0 - 2nd Quarter  ", " 0.0 ", "2nd Quarter"],
  ])("%s beside %s prints %s", (period, clock, expected) => {
    expect(trustedLiveClock(period, clock)).toEqual({ period: expected, gameClock: "" });
    expect(formatLiveClockLabel(period, clock, " · ")).toBe(expected);
  });

  test("a separate clock that reads zero in another spelling goes with it", () => {
    // Two writers spell the same reading two ways. Dropping only the lead would
    // print `2nd Quarter 0:00`, which is the same false pair in the other slot.
    expect(trustedLiveClock("0.0 - 2nd Quarter", "0:00", NBA)).toEqual({
      period: "2nd Quarter",
      gameClock: "",
    });
  });

  test("a separate clock that is still running is a second reading, and stays", () => {
    expect(trustedLiveClock("0.0 - 2nd Quarter", "11:42", NBA)).toEqual({
      period: "2nd Quarter",
      gameClock: "11:42",
    });
  });
});

describe("B · THE OPEN PAGE — the header and the readout read one selector", () => {
  /** `app/events/[id]/page.tsx`'s own composition over `restingGameClock`. */
  const header = (point: Parameters<typeof restingGameClock>[0]) => {
    const resting = restingGameClock(point, NBA);
    return [resting.period, resting.clockIsCurrent ? resting.gameClock : ""]
      .filter(Boolean)
      .join(" · ");
  };

  test("the newest row's own pair prints the quarter alone", () => {
    const point = {
      timestamp: "2026-10-23T23:48:19+00:00",
      period: SPECIMEN.period,
      clock: SPECIMEN.clock,
    };
    expect(restingGameClock(point, NBA)).toMatchObject({ period: "2nd Quarter", gameClock: "" });
    expect(header(point)).toBe("2nd Quarter");
  });

  test("so does a zero-led period beside a clock carried from the last quarter", () => {
    const point = {
      timestamp: "2026-10-23T23:48:19+00:00",
      period: SPECIMEN.period,
      clock: "0.0",
      clockApprox: true,
      clockObservedAt: "2026-10-23T23:46:02+00:00",
    };
    expect(header(point)).toBe("2nd Quarter");
  });
});

describe("C · THE OTHER DIRECTION — a clock that is still running keeps its place", () => {
  test.each([
    ["10:33 - 2nd Quarter", "10:33"], // the fresh load beside the specimen
    ["12:00 - 2nd Quarter", "12:00"], // a quarter that has just started, read correctly
    ["10:00 - 1st Quarter", "10:00"], // contains "0:00" and is not zero
    ["20:00 - 1st Period", "20:00"],
    ["0.4 - 4th Quarter", "0.4"], // tenths left are the game
    ["0:05 - 2nd Quarter", "0:05"],
    ["0:10 - 2nd Half", "0:10"],
  ])("%s is printed whole", (period, clock) => {
    expect(trustedLiveClock(period, clock, NBA)).toEqual({ period, gameClock: "" });
    expect(formatLiveClockLabel(period, clock, " · ", NBA)).toBe(period);
  });

  test("a separate zero beside a bare period is a play's own moment, and stays", () => {
    // `GamePlayCard` names a scoring play's moment through this function, over
    // the play's own number and clock: a kick as the half expires happened at
    // `Q2 0:00`. The rule is the composed lead only, so it cannot reach this.
    const nfl = "americanfootball_nfl";
    expect(trustedLiveClock(formatPeriod("2", nfl), "0:00", nfl)).toEqual({
      period: "Q2",
      gameClock: "0:00",
    });
    expect(trustedLiveClock(formatPeriod("4", NBA), "0.0", NBA)).toEqual({
      period: "Q4",
      gameClock: "0.0",
    });
  });

  test("the break between the two quarters still prints its own name", () => {
    expect(formatLiveClockLabel("End of 1st Quarter", "0.0", " · ", NBA)).toBe("End of 1st Quarter");
    expect(formatLiveClockLabel("Halftime", "0.0", " · ", NBA)).toBe("Halftime");
  });
});
