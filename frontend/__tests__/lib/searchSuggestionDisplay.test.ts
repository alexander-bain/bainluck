/**
 * #1620 — the search dropdown's row logic, now shared by the desktop SearchBar
 * and the phone MobileSearchOverlay.
 *
 * ## What was wrong
 *
 * The two dropdowns are mutually exclusive by viewport (`layout.tsx` mounts
 * `MobileSearchTrigger` in a `md:hidden` container and `SearchBar` in a
 * `hidden md:block` one), and their row JSX was duplicated. #993 Slice A —
 * "lead with the answer" — was written into the desktop copy only, so it never
 * reached a single phone. Phones did not regress; they were never brought along.
 *
 * ## Why these assertions are shaped the way they are
 *
 * Every clock assertion injects `now` rather than seeding off `Date.now()`
 * (gotcha #44), and the locale-formatted branches are asserted STRUCTURALLY —
 * "a bare clock time" / "starts with a weekday" — not against literal strings.
 * A literal like "7:35 PM" passes on a PDT laptop and reds in CI's UTC; that
 * exact mistake has red-ed master before.
 */
import type { TypeaheadSuggestion } from "../../lib/api";
import { SUSPENDED_LABEL } from "../../lib/eventState";
import {
  MOVEMENT_MIN_ABS,
  countAnswersShown,
  formatEventTime,
  formatFuturesName,
  stripSeasonYear,
  futuresAnswer,
  isMovementWorthShowing,
  suggestionDisplayText,
  suggestionSubtitle,
  suggestionTypeLabel,
  teamFallbackIcon,
  teamSeasonAnswers,
  toPercent,
  TEAM_SEASON_ANSWER_LIMIT,
} from "../../lib/searchSuggestionDisplay";

/** A fixed instant. Never `new Date()` — see the header note. */
const NOW = new Date("2026-08-09T18:00:00.000Z");

function suggestion(over: Partial<TypeaheadSuggestion>): TypeaheadSuggestion {
  return { type: "futures", text: "A market", ...over } as TypeaheadSuggestion;
}

describe("formatFuturesName", () => {
  test("strips a league playoff prefix", () => {
    expect(formatFuturesName("NBA Playoffs: Eastern Conference Winner")).toBe(
      "Eastern Conference Winner"
    );
    expect(formatFuturesName("MLB Playoff: World Series Winner")).toBe("World Series Winner");
  });

  test("strips a trailing season year", () => {
    expect(formatFuturesName("Oscars Best Picture 2027")).toBe("Oscars Best Picture");
    expect(formatFuturesName("Premier League Winner 2026-27")).toBe("Premier League Winner");
  });

  test("leaves an ordinary name untouched", () => {
    expect(formatFuturesName("MLB: Next Red Sox Manager")).toBe("MLB: Next Red Sox Manager");
  });
});

// #8407 — production 2026-09-24: `/search?q=fed` printed "How many Fed rate cuts in".
describe("stripSeasonYear — a year the question needs is not a season label", () => {
  test.each([
    ["How many Fed rate cuts in 2026?", "How many Fed rate cuts in 2026?"],
    ["What will Fed Rate hit before 2027?", "What will Fed Rate hit before 2027?"],
    ["Jerome Powell out of Fed Board by 2027", "Jerome Powell out of Fed Board by 2027"],
    ["Fed rate at the end of 2026", "Fed rate at the end of 2026"],
    ["Recession in 2026-27?", "Recession in 2026-27?"],
  ])("keeps %j", (name, want) => {
    expect(stripSeasonYear(name)).toBe(want);
  });

  test.each([
    ["Oscars Best Picture 2027", "Oscars Best Picture"],
    ["Premier League Winner 2026-27", "Premier League Winner"],
    ["Democratic Presidential Nominee 2028?", "Democratic Presidential Nominee?"],
    ["World Series Winner 2026", "World Series Winner"],
    // "Bahrain" / "Toronto" END in a connector's letters; the connector must be a whole word.
    ["Grand Prix of Bahrain 2026", "Grand Prix of Bahrain"],
    ["Mayor of Toronto 2026", "Mayor of Toronto"],
  ])("strips the label from %j", (name, want) => {
    expect(stripSeasonYear(name)).toBe(want);
  });

  test("the typeahead keeps a year after a connector", () => {
    expect(formatFuturesName("Fed rate cut before 2027")).toBe("Fed rate cut before 2027");
    expect(formatFuturesName("NBA Playoffs: Champion in 2027")).toBe("Champion in 2027");
  });
});

describe("formatEventTime", () => {
  test("a game already under way reads as Recently", () => {
    expect(formatEventTime("2026-08-09T17:35:00.000Z", NOW)).toBe("Recently");
  });

  test("inside the hour it counts down in minutes", () => {
    // This is the line the phone was missing: 45 minutes out, not "Sun, Aug 9".
    expect(formatEventTime("2026-08-09T18:45:00.000Z", NOW)).toBe("In 45 min");
  });

  // Jest pins TZ=UTC (jest.config.js), so "today" below is the UTC calendar day.
  test("later today it is a bare clock time, with no weekday", () => {
    // NOW is 18:00 on Aug 9; 21:00 the same day is 3 hours out.
    expect(formatEventTime("2026-08-09T21:00:00.000Z", NOW)).toBe("9:00 PM UTC");
  });

  test("#8513: under 24 hours away but on tomorrow's date says Tomorrow", () => {
    // 23h51m out — the old `diffHours < 24` rule printed a bare "5:51 PM",
    // which beside tonight's live game reads as tonight.
    expect(formatEventTime("2026-08-10T17:51:00.000Z", NOW)).toBe("Tomorrow 5:51 PM UTC");
  });

  test("#8513: just after midnight is tomorrow, not tonight", () => {
    expect(formatEventTime("2026-08-10T01:30:00.000Z", NOW)).toBe("Tomorrow 1:30 AM UTC");
  });

  test("tomorrow stays Tomorrow even when it is more than 24 hours out", () => {
    const lateNow = new Date("2026-08-09T22:00:00.000Z");
    expect(formatEventTime("2026-08-10T23:00:00.000Z", lateNow)).toBe("Tomorrow 11:00 PM UTC");
  });

  test("the last minute of today is still a bare clock time", () => {
    expect(formatEventTime("2026-08-09T23:59:00.000Z", NOW)).toBe("11:59 PM UTC");
  });

  test("beyond a day it leads with the weekday", () => {
    const out = formatEventTime("2026-08-12T01:30:00.000Z", NOW);
    expect(out).toMatch(/^(Sun|Mon|Tue|Wed|Thu|Fri|Sat),/);
  });
});

describe("futuresAnswer", () => {
  test("returns the leader and the runner-up when both are priced", () => {
    const answer = futuresAnswer(
      suggestion({
        top_outcomes: [
          { name: "Yes", probability: 0.67, movement: 0.05 },
          { name: "No", probability: 0.33, movement: -0.05 },
        ],
      })
    );
    expect(answer?.leader.name).toBe("Yes");
    expect(answer?.second?.name).toBe("No");
    expect(answer?.movement).toBe(0.05);
  });

  test("skips unpriced outcomes rather than rendering a blank probability", () => {
    const answer = futuresAnswer(
      suggestion({
        top_outcomes: [
          { name: "Unpriced", probability: null, movement: null },
          { name: "Priced", probability: 0.4, movement: null },
        ],
      })
    );
    expect(answer?.leader.name).toBe("Priced");
    expect(answer?.second).toBeNull();
    expect(answer?.movement).toBe(0);
  });

  test("returns null when nothing is priced at all", () => {
    expect(
      futuresAnswer(
        suggestion({ top_outcomes: [{ name: "Unpriced", probability: null, movement: null }] })
      )
    ).toBeNull();
    expect(futuresAnswer(suggestion({ top_outcomes: [] }))).toBeNull();
    expect(futuresAnswer(suggestion({}))).toBeNull();
  });

  test("an incoherent field is passed through, NOT suppressed", () => {
    // Production really returns this for "MLB: Next Red Sox Manager" — three
    // outcomes at 100%. That is gap-list K6, owned by calibration/data, and the
    // desktop dropdown already shows it. Suppressing it here would also hide
    // legitimate independent-binary fields, which do sum over 100% (gotcha #23).
    // Parity means porting the display faithfully, not inventing a new rule.
    const answer = futuresAnswer(
      suggestion({
        top_outcomes: [
          { name: "Manager H", probability: 1.0, movement: null },
          { name: "Manager L", probability: 1.0, movement: null },
        ],
      })
    );
    expect(answer?.leader.probability).toBe(1.0);
    expect(answer?.second?.probability).toBe(1.0);
  });
});

describe("movement threshold", () => {
  test("2 points is the floor, in both directions", () => {
    expect(MOVEMENT_MIN_ABS).toBe(0.02);
    expect(isMovementWorthShowing(0.02)).toBe(true);
    expect(isMovementWorthShowing(-0.02)).toBe(true);
    expect(isMovementWorthShowing(0.019)).toBe(false);
    expect(isMovementWorthShowing(-0.019)).toBe(false);
    expect(isMovementWorthShowing(0)).toBe(false);
  });

  test("toPercent rounds to a whole number", () => {
    expect(toPercent(0.6721)).toBe(67);
    expect(toPercent(0.005)).toBe(1);
    expect(toPercent(1)).toBe(100);
  });
});

describe("countAnswersShown", () => {
  test("counts only futures rows that actually lead with a price", () => {
    expect(
      countAnswersShown([
        suggestion({ type: "futures", top_outcomes: [{ name: "Yes", probability: 0.6, movement: null }] }),
        suggestion({ type: "futures", top_outcomes: [] }),
        suggestion({ type: "futures", top_outcomes: [{ name: "?", probability: null, movement: null }] }),
        suggestion({ type: "event", commence_time: "2026-08-09T18:45:00.000Z" }),
        suggestion({ type: "team" }),
      ])
    ).toBe(1);
  });

  test("an empty dropdown counts zero rather than throwing", () => {
    expect(countAnswersShown([])).toBe(0);
  });
});

describe("suggestionDisplayText", () => {
  test("cleans futures names and leaves every other type alone", () => {
    expect(suggestionDisplayText(suggestion({ type: "futures", text: "NBA Playoffs: Winner 2027" })))
      .toBe("Winner");
    expect(
      suggestionDisplayText(suggestion({ type: "event", text: "Athletics at Boston Red Sox" }))
    ).toBe("Athletics at Boston Red Sox");
  });
});

describe("suggestionTypeLabel", () => {
  test("maps every suggestion type to its chip", () => {
    expect(suggestionTypeLabel(suggestion({ type: "team" }))).toBe("Team");
    expect(suggestionTypeLabel(suggestion({ type: "event" }))).toBe("Game");
    expect(suggestionTypeLabel(suggestion({ type: "event_concept" }))).toBe("Event");
    expect(suggestionTypeLabel(suggestion({ type: "hub" }))).toBe("Hub");
    expect(suggestionTypeLabel(suggestion({ type: "futures" }))).toBe("Futures");
  });
});

describe("suggestionSubtitle", () => {
  test("a live game says so", () => {
    const sub = suggestionSubtitle(
      suggestion({ type: "event", status: "live", commence_time: "2026-08-09T17:35:00.000Z" }),
      NOW
    );
    expect(sub).toEqual({ kind: "event-time", text: "Live now" });
  });

  test("an upcoming game gets the countdown, not a bare date", () => {
    const sub = suggestionSubtitle(
      suggestion({
        type: "event",
        status: "scheduled",
        commence_time: "2026-08-09T18:45:00.000Z",
      }),
      NOW
    );
    expect(sub).toEqual({ kind: "event-time", text: "In 45 min" });
  });

  test("a game with no commence_time renders NO second line", () => {
    expect(suggestionSubtitle(suggestion({ type: "event", status: "scheduled" }), NOW)).toBeNull();
  });

  // #4411: the dropdown answers a player's name with their next match, or their
  // LAST one when nothing is upcoming. Both statuses the backend's `or-last`
  // arm can serve are covered, because it selects on `completed` OR `closed`
  // and only one of them being labelled is the same bug half-fixed.
  test.each(["completed", "closed"])(
    "a finished game (%s) says Final, not a bare date",
    (status) => {
      const sub = suggestionSubtitle(
        suggestion({
          type: "event",
          status,
          commence_time: "2026-08-08T17:35:00.000Z",
        }),
        NOW
      );
      expect(sub).toEqual({ kind: "event-time", text: "Final" });
    }
  );

  // #9226: once #9211 offered today's final, the row said the game was over but
  // not who won. The payload now carries the pair on finished rows only.
  describe("a finished game prints its result (#9226)", () => {
    const final = (over: Partial<TypeaheadSuggestion>) =>
      suggestionSubtitle(
        suggestion({
          type: "event",
          text: "Kansas City Chiefs at Miami Dolphins",
          status: "completed",
          commence_time: "2026-09-27T17:00:00.000Z",
          ...over,
        }),
        NOW
      );

    test("the production specimen: Chiefs 24 at Dolphins 10 reads AWAY first", () => {
      // Home and away differ, so a swapped order cannot pass.
      expect(final({ home_score: 10, away_score: 24 })).toEqual({
        kind: "event-time",
        text: "Final · 24 – 10",
      });
    });

    test("a closed row prints its result too", () => {
      expect(final({ status: "closed", home_score: 3, away_score: 2 })).toEqual({
        kind: "event-time",
        text: "Final · 2 – 3",
      });
    });

    test("0–0 is a result, not an absence", () => {
      expect(final({ home_score: 0, away_score: 0 })).toEqual({
        kind: "event-time",
        text: "Final · 0 – 0",
      });
    });

    test("no scores keeps the bare Final", () => {
      expect(final({})).toEqual({ kind: "event-time", text: "Final" });
    });

    test.each([
      ["home only", { home_score: 7 }],
      ["away only", { away_score: 7 }],
      ["a null side", { home_score: 7, away_score: null as unknown as number }],
      ["a non-finite side", { home_score: 7, away_score: NaN }],
    ])("half a score (%s) is not a result: bare Final", (_label, over) => {
      expect(final(over)).toEqual({ kind: "event-time", text: "Final" });
    });

    test("a live row never prints a score, even if one rides it", () => {
      expect(final({ status: "live", home_score: 1, away_score: 0 })).toEqual({
        kind: "event-time",
        text: "Live now",
      });
    });
  });

  test("a finished game does not fall through to the vague past-tense wording", () => {
    // `formatEventTime` collapses EVERY past instant to "Recently". Before
    // #4411 nothing finished could reach this branch, so that was harmless;
    // the `or-last` arm now serves finished matches and "Recently" would be
    // the dropdown's answer to "when was Alcaraz's last match".
    const sub = suggestionSubtitle(
      suggestion({
        type: "event",
        status: "completed",
        commence_time: "2026-08-08T17:35:00.000Z",
      }),
      NOW
    );
    expect((sub as { text: string }).text).not.toBe("Recently");
  });

  // #9493: latency's typeahead now serves today's started `suspended` match.
  // It fell through to formatEventTime and read "Pereira at Dickerson ·
  // Recently". It wears the event page's badge, SUSPENDED_LABEL, instead.
  describe("a match with no reported result wears the event page's badge (#9493)", () => {
    const event = (over: Partial<TypeaheadSuggestion>) =>
      suggestionSubtitle(
        suggestion({ type: "event", text: "Pereira at Dickerson", ...over }),
        NOW
      );

    test("a suspended match says 'No result reported', not 'Recently'", () => {
      expect(event({ status: "suspended", commence_time: "2026-08-09T15:00:00.000Z" })).toEqual({
        kind: "event-time",
        text: SUSPENDED_LABEL,
      });
      expect(SUSPENDED_LABEL).toBe("No result reported");
    });

    test("a suspended row's partial score is not printed as a result", () => {
      expect(
        event({
          status: "suspended",
          commence_time: "2026-08-09T15:00:00.000Z",
          home_score: 1,
          away_score: 0,
        })
      ).toEqual({ kind: "event-time", text: SUSPENDED_LABEL });
    });

    test("a 'scheduled' row hours past its kickoff gets the same badge", () => {
      expect(event({ status: "scheduled", commence_time: "2026-08-09T15:00:00.000Z" })).toEqual({
        kind: "event-time",
        text: SUSPENDED_LABEL,
      });
    });

    // The other direction: inside the event page's own grace window a late
    // `scheduled` row is still plausibly starting, so it keeps the time word.
    test("a 'scheduled' row inside the grace window keeps its time wording", () => {
      expect(event({ status: "scheduled", commence_time: "2026-08-09T17:00:00.000Z" })).toEqual({
        kind: "event-time",
        text: "Recently",
      });
    });
  });

  // #9550: production 2026-09-29, event 15320435 — the dropdown said "No result
  // reported" while the page one tap away said "Settled · Pereira wins". A row
  // the venue graded says the page's words; an ungraded one keeps the badge.
  describe("a match the venue graded says what its event page says (#9550)", () => {
    const suspended = (over: Partial<TypeaheadSuggestion>) =>
      suggestionSubtitle(
        suggestion({
          type: "event",
          text: "Pereira at Dickerson",
          status: "suspended",
          commence_time: "2026-08-09T15:00:00.000Z",
          ...over,
        }),
        NOW
      );

    test("a graded winner is named: 'Settled · Pereira wins'", () => {
      expect(
        suspended({ venue_settled: true, venue_settled_result: "Pereira wins" })
      ).toEqual({ kind: "event-time", text: "Settled · Pereira wins" });
    });

    test("graded with no named result says 'Settled' alone", () => {
      expect(suspended({ venue_settled: true, venue_settled_result: null })).toEqual({
        kind: "event-time",
        text: "Settled",
      });
    });

    // The other direction: an ungraded suspended row keeps the badge, and a
    // result string without the flag is not a grade.
    test("not graded keeps 'No result reported'", () => {
      expect(suspended({ venue_settled: false, venue_settled_result: "Pereira wins" })).toEqual({
        kind: "event-time",
        text: SUSPENDED_LABEL,
      });
      expect(suspended({})).toEqual({ kind: "event-time", text: SUSPENDED_LABEL });
    });

    // The flag cannot move a row outside the no-result arm: a live match and a
    // scheduled one inside its grace window keep their own words.
    test("a live or on-time row ignores a stray settled flag", () => {
      const graded = { venue_settled: true, venue_settled_result: "Pereira wins" };
      expect(suspended({ status: "live", ...graded })).toEqual({
        kind: "event-time",
        text: "Live now",
      });
      expect(
        suspended({ status: "scheduled", commence_time: "2026-08-09T17:00:00.000Z", ...graded })
      ).toEqual({ kind: "event-time", text: "Recently" });
    });
  });

  // #9208: the typeahead serves ESPN's stoppage word on a `suspended` row
  // (backend `_typeahead_stoppage`, live at ee80e5b97c). The dropdown printed
  // "No result reported" for a called-off game while the team page and cards
  // said "Canceled". Fixtures are the served shape: the key is present only on
  // a suspended row, and carries the word ESPN's period held.
  describe("a called-off match says why it has no result (#9208)", () => {
    const served = (over: Record<string, unknown>) =>
      suggestionSubtitle(
        JSON.parse(
          JSON.stringify({
            type: "event",
            text: "New York Yankees at Baltimore Orioles",
            event_id: 15319530,
            status: "suspended",
            sport: "baseball_mlb",
            commence_time: "2026-08-09T15:00:00+00:00",
            ...over,
          })
        ) as TypeaheadSuggestion,
        NOW
      );

    test("a canceled game says 'Canceled', not 'No result reported'", () => {
      expect(served({ stoppage: "Canceled" })).toEqual({ kind: "event-time", text: "Canceled" });
    });

    test("a postponed game says 'Postponed'", () => {
      expect(served({ stoppage: "Postponed" })).toEqual({ kind: "event-time", text: "Postponed" });
    });

    // The allowlist, not the raw string: a word the cards do not know keeps
    // the badge, so a stray live period can never print as a stoppage.
    test("an unlisted word is never printed raw — the badge stays", () => {
      for (const word of ["Delayed", "End 9th", "", "   "]) {
        expect(served({ stoppage: word })).toEqual({ kind: "event-time", text: SUSPENDED_LABEL });
      }
      expect(served({ stoppage: null })).toEqual({ kind: "event-time", text: SUSPENDED_LABEL });
      expect(served({})).toEqual({ kind: "event-time", text: SUSPENDED_LABEL });
    });

    // A venue grade is the answer; the stoppage only explains its absence.
    test("a venue-graded row keeps 'Settled · …' over the stoppage word", () => {
      expect(
        served({ stoppage: "Canceled", venue_settled: true, venue_settled_result: "Yankees win" })
      ).toEqual({ kind: "event-time", text: "Settled · Yankees win" });
    });

    // The word cannot move a row outside the no-result arm.
    test("a live, finished or on-time row ignores a stray stoppage", () => {
      expect(served({ status: "live", stoppage: "Canceled" })).toEqual({
        kind: "event-time",
        text: "Live now",
      });
      expect(served({ status: "completed", stoppage: "Canceled" })).toEqual({
        kind: "event-time",
        text: "Final",
      });
      expect(
        served({ status: "scheduled", commence_time: "2026-08-09T17:00:00+00:00", stoppage: "Canceled" })
      ).toEqual({ kind: "event-time", text: "Recently" });
    });
  });

  test("a priced futures row leads with the answer", () => {
    const sub = suggestionSubtitle(
      suggestion({
        type: "futures",
        market_type_label: "Championship",
        top_outcomes: [{ name: "Yes", probability: 0.62, movement: 0.03 }],
      }),
      NOW
    );
    expect(sub?.kind).toBe("futures-answer");
  });

  // BOTH DIRECTIONS (gotcha #43): the answer must appear when it exists AND the
  // old label must survive when it does not. A parity fix that swallowed the
  // fallback would be a regression dressed as an improvement.
  test("an unpriced futures row still falls back to its label", () => {
    const sub = suggestionSubtitle(
      suggestion({ type: "futures", market_type_label: "Championship", top_outcomes: [] }),
      NOW
    );
    expect(sub).toEqual({ kind: "futures-label", text: "Championship" });
  });

  test("an unpriced, unlabelled futures row renders NO second line", () => {
    expect(suggestionSubtitle(suggestion({ type: "futures", top_outcomes: [] }), NOW)).toBeNull();
  });

  test("concepts and hubs keep their subtitles", () => {
    expect(
      suggestionSubtitle(suggestion({ type: "event_concept", sport_key: "tennis" }), NOW)
    ).toEqual({ kind: "concept", text: "Event · tennis" });
    expect(suggestionSubtitle(suggestion({ type: "event_concept" }), NOW)).toEqual({
      kind: "concept",
      text: "Event",
    });
    expect(suggestionSubtitle(suggestion({ type: "hub" }), NOW)).toEqual({
      kind: "hub",
      text: "Browse all markets",
    });
  });

  test("a team row has no subtitle", () => {
    expect(suggestionSubtitle(suggestion({ type: "team" }), NOW)).toBeNull();
  });
});

describe("the real production payload", () => {
  // Captured verbatim from GET /api/events/typeahead?q=red+sox on production,
  // 2026-08-09 ~11:15 PT. This is the payload the phone was throwing away.
  const LIVE: TypeaheadSuggestion[] = [
    { type: "team", text: "Boston Red Sox", sport_key: "baseball_mlb" },
    {
      type: "event",
      text: "Athletics at Boston Red Sox",
      status: "live",
      commence_time: "2026-08-09T17:35:00+00:00",
    },
    {
      type: "event",
      text: "Boston Red Sox at Toronto Blue Jays",
      status: "scheduled",
      commence_time: "2026-08-10T23:07:00+00:00",
    },
    { type: "event_concept", text: "The Emmys" },
    {
      type: "futures",
      text: "MLB: Next Red Sox Manager",
      top_outcomes: [
        { name: "Manager H", probability: 1.0, movement: null },
        { name: "Manager L", probability: 1.0, movement: null },
        { name: "Manager M", probability: 1.0, movement: null },
      ],
    },
    {
      type: "futures",
      text: "Boston Red Sox vs. Los Angeles Dodgers",
      top_outcomes: [
        { name: "Boston Red Sox vs. Los Angeles Dodgers", probability: 0.5, movement: null },
        { name: "NRFI", probability: 0.5, movement: 0.02 },
      ],
    },
  ] as TypeaheadSuggestion[];

  test("every futures row in the live payload now carries an answer", () => {
    const futures = LIVE.filter((s) => s.type === "futures");
    expect(futures.length).toBe(2);
    for (const f of futures) {
      expect(suggestionSubtitle(f, NOW)?.kind).toBe("futures-answer");
    }
  });

  test("the live game reads 'Live now' and the next one names its day", () => {
    expect(suggestionSubtitle(LIVE[1], NOW)).toEqual({ kind: "event-time", text: "Live now" });
    // Next game is on the following calendar day, so it says so (#8513) —
    // never a bare clock time beside a game that is live right now.
    expect(suggestionSubtitle(LIVE[2], NOW)).toEqual({
      kind: "event-time",
      text: "Tomorrow 11:07 PM UTC",
    });
  });

  test("the NRFI row's +2pt move clears the arrow threshold", () => {
    const answer = futuresAnswer(LIVE[5]);
    expect(answer?.second?.name).toBe("NRFI");
    expect(isMovementWorthShowing(answer?.second?.movement ?? 0)).toBe(true);
  });
});

/**
 * T2-1 (#5058) — the team row answers the season question without being opened.
 *
 * The server elects WHICH threshold is named and in what order the two facts
 * read; this layer only decides what can be rendered honestly. So the tests
 * here are about refusals: a fact that would print as `NaN%`, `0%` from a
 * missing number, or a blank label is dropped, because a reader cannot tell a
 * broken number from a real one and both look like our opinion.
 */
describe("a team row's season answers (#5058)", () => {
  const PATRIOTS = suggestion({
    type: "team",
    text: "New England Patriots",
    team_id: 11,
    sport_key: "americanfootball_nfl",
    season_answers: [
      { key: "season_wins", label: "10+ regular-season wins", probability: 0.465, threshold: 10 },
      { key: "make_playoffs", label: "Make Playoffs", probability: 0.4905 },
    ],
  });

  test("both facts reach the subtitle, in the order the server sent", () => {
    const sub = suggestionSubtitle(PATRIOTS, NOW);
    expect(sub?.kind).toBe("team-season");
    expect(sub && "answers" in sub && sub.answers.map((a) => a.label)).toEqual([
      "10+ regular-season wins",
      "Make Playoffs",
    ]);
  });

  test("the numbers a reader sees are the server's, rounded once", () => {
    const sub = suggestionSubtitle(PATRIOTS, NOW);
    const answers = sub && "answers" in sub ? sub.answers : [];
    expect(answers.map((a) => toPercent(a.probability))).toEqual([47, 49]);
  });

  test("a team with no answers keeps the row it always had", () => {
    const bare = suggestion({ type: "team", text: "Dallas Baptist Patriots", team_id: 894 });
    expect(suggestionSubtitle(bare, NOW)).toBeNull();
    expect(teamSeasonAnswers(bare)).toEqual([]);
  });

  // #9245: 'cowboys' on production 2026-09-28 00:36Z — two sports, one crest.
  test("a team with no answers names its league, so a same-name pair from two sports can be told apart", () => {
    const baseball = suggestion({ type: "team", text: "McNeese", team_id: 14698, sport_key: "baseball_ncaa" });
    const hoops = suggestion({ type: "team", text: "McNeese Cowboys", team_id: 1076, sport_key: "basketball_ncaab" });
    expect(suggestionSubtitle(baseball, NOW)).toEqual({ kind: "team-league", text: "NCAA Baseball" });
    expect(suggestionSubtitle(hoops, NOW)).toEqual({ kind: "team-league", text: "NCAAB" });
  });

  test("a team WITH answers keeps its answers, not the league", () => {
    const sub = suggestionSubtitle({ ...PATRIOTS, sport_key: "americanfootball_nfl" }, NOW);
    expect(sub?.kind).toBe("team-season");
  });

  test("an empty list is a row with no second line, never an empty one", () => {
    const empty = suggestion({ type: "team", text: "Somewhere United", season_answers: [] });
    expect(suggestionSubtitle(empty, NOW)).toBeNull();
  });

  test.each([
    ["a number that is not a number", NaN],
    ["a probability above one", 1.4],
    ["a negative probability", -0.2],
  ])("%s is dropped rather than printed", (_label, probability) => {
    const broken = suggestion({
      type: "team",
      text: "New England Patriots",
      season_answers: [
        { key: "season_wins", label: "10+ regular-season wins", probability } as never,
        { key: "make_playoffs", label: "Make Playoffs", probability: 0.4905 },
      ],
    });
    expect(teamSeasonAnswers(broken).map((a) => a.key)).toEqual(["make_playoffs"]);
  });

  test("a fact with no label is dropped", () => {
    const unlabelled = suggestion({
      type: "team",
      text: "New England Patriots",
      season_answers: [
        { key: "season_wins", label: "", probability: 0.465 } as never,
        { key: "make_playoffs", label: "Make Playoffs", probability: 0.4905 },
      ],
    });
    expect(teamSeasonAnswers(unlabelled).map((a) => a.key)).toEqual(["make_playoffs"]);
  });

  test("a third fact does not silently appear on a two-fact row", () => {
    const three = suggestion({
      type: "team",
      text: "New England Patriots",
      season_answers: [
        { key: "season_wins", label: "10+ regular-season wins", probability: 0.465 },
        { key: "make_playoffs", label: "Make Playoffs", probability: 0.4905 },
        { key: "season_wins", label: "Win the division", probability: 0.315 },
      ],
    });
    expect(teamSeasonAnswers(three)).toHaveLength(TEAM_SEASON_ANSWER_LIMIT);
  });

  test("season answers on a non-team row are ignored", () => {
    const futures = suggestion({
      type: "futures",
      text: "NFL Super Bowl Winner",
      season_answers: [
        { key: "make_playoffs", label: "Make Playoffs", probability: 0.4905 },
      ],
    });
    expect(teamSeasonAnswers(futures)).toEqual([]);
  });
});

// #8538 — a logo-less team row showed 🏀 whatever its sport. The keys below are
// the production ones: Worcester Red Sox is `baseball_milb` with no logo.
describe("teamFallbackIcon", () => {
  const team = (sport_key?: string) => suggestion({ type: "team", text: "A team", sport_key });

  test.each([
    ["baseball_milb", "⚾"],
    ["soccer_usa_mls", "⚽"],
    ["soccer_epl", "⚽"],
    ["icehockey_ahl", "🏒"],
    ["americanfootball_ncaaf", "🏈"],
    ["basketball_nba", "🏀"],
  ])("%s draws its own sport's icon", (key, icon) => {
    expect(teamFallbackIcon(team(key))).toBe(icon);
  });

  test("a sport we have no icon for draws the neutral trophy, not a ball", () => {
    expect(teamFallbackIcon(team("handball_germany_bundesliga"))).toBe("🏆");
    expect(teamFallbackIcon(team(undefined))).toBe("🏆");
  });
});
