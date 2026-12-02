/**
 * ux/1058 / #2948 — THE LEAGUE PAGE'S SECTION RULE.
 *
 * ═══ WHAT THIS GRADES, AND WITH WHAT ═══
 *
 * `buildLeagueSections` is a NEW module, so "revert to the parent" is a
 * collection error rather than a red arm — red-first grades a CHANGE, and this
 * is an ADDITION (ux/1019). The arms that grade it are therefore the
 * COUNTER-CASES named in the cert: the ordering mutated, the authority swapped
 * for a raw status test, and the sort direction flipped. The RENDERED half has
 * a genuine red arm and lives in
 * `__tests__/capture/leaguePageSections2948.test.tsx`.
 *
 * ═══ THE CORPUS IS REAL AND ITS SHAPE IS ASSERTED ═══
 *
 * `fixtures/leagueUsOpen.20260904.json` is `GET /api/events?sport=
 * tennis_atp_us_open&days=14` off production, captured while building the
 * repair, trimmed to the fields the page reads. Every number below is read out
 * of it rather than transcribed, so a claim cannot decay into a comment.
 *
 * ⚠️ CENSUS, AND IT IS A LIMITATION WORTH STATING: **the real payload carries no
 * live row.** The US Open match that was live when #2948 was filed had finished
 * by the time this was built. So the live-bucket arms below are SYNTHETIC and
 * say so, and the production post-deploy check cannot exercise the live arm
 * either until a match is actually in progress (ux/1032, ux/1040 — report an
 * unexercised arm as unavailable, never as passed).
 */

import realPayload from "../fixtures/leagueUsOpen.20260904.json";
import {
  buildLeagueSections as buildLeagueSectionsAt,
  leagueSectionKey,
  leagueSubtitle,
  startedWithNothingToShow,
} from "@/lib/sports/leagueSections";
import type { Event, EventStatus } from "@/lib/types";

const REAL_EVENTS = realPayload.events as unknown as Event[];

/**
 * 🔴 #3211 — THE CORPUS IS A MOMENT, SO THE CLOCK MUST BE THAT MOMENT.
 *
 * `buildLeagueSections` used to branch on nothing time-dependent and said so in
 * its docblock. It now does: a row that still says `scheduled` more than two
 * hours after its own kickoff is not upcoming, it is a match that should have
 * been played and was never reported — which is the state 171 US Open matches
 * were in on production while being reachable from no rail at all.
 *
 * That makes this fixture's meaning depend on when you read it. The capture is
 * `GET /api/events?sport=tennis_atp_us_open&days=14` taken on 2026-09-04, and
 * against TODAY's wall clock all fifteen of its "scheduled" rows are now days
 * past their kickoff — so the module correctly buckets them as result-less, and
 * every count below would decay from "15 upcoming" to "15 unreported" purely by
 * the passage of time. That is a rotting anchor (gotcha #44), not a defect, and
 * the fix is the one that gotcha names: evaluate the snapshot at the snapshot's
 * own instant.
 *
 * Derived from the corpus rather than transcribed — after its newest Final and
 * before its soonest fixture is exactly the moment the endpoint was called —
 * and asserted to be so by the CONTROL in section A, so it cannot silently
 * stop being the capture's own time.
 */
const CAPTURED_AT = new Date("2026-09-04T14:00:00Z").getTime();

/** Every call in this file reads the corpus's own clock unless it says otherwise. */
const buildLeagueSections = (events: Event[], now: number = CAPTURED_AT) =>
  buildLeagueSectionsAt(events, now);

/** A minimal event. Nothing is defaulted that an arm needs to vary. */
function ev(
  id: number,
  status: EventStatus,
  commence_time: string,
  completed_at?: string | null,
): Event {
  return {
    id,
    external_id: `x${id}`,
    sport: "tennis_atp_us_open",
    home_team: `Home ${id}`,
    away_team: `Away ${id}`,
    commence_time,
    completed_at: completed_at ?? null,
    status,
    home_score: null,
    away_score: null,
  } as Event;
}

/** The same row with a last score on it (#3016: a paused match that has one). */
function scored(event: Event, home: number, away: number): Event {
  return { ...event, home_score: home, away_score: away };
}

const ids = (events: Event[]) => events.map((e) => e.id);
const sectionKeys = (events: Event[]) => buildLeagueSections(events).map((s) => s.key);

// ───────────────────────────────────────────────────────────────────────────
// A · the real payload: the defect, and what the rule does to it
// ───────────────────────────────────────────────────────────────────────────
describe("ux/1058 · the shipped payload is the defect", () => {
  test("CONTROL: the corpus is the real endpoint's order, ascending by commence_time", () => {
    const times = REAL_EVENTS.map((e) => new Date(e.commence_time).getTime());
    expect(times.length).toBe(32);
    expect([...times].sort((a, b) => a - b)).toEqual(times);
  });

  test("the payload puts 17 finished games ahead of the first upcoming one", () => {
    const firstUpcoming = REAL_EVENTS.findIndex((e) => e.status === "scheduled");
    expect(firstUpcoming).toBe(17);
    const finishedAbove = REAL_EVENTS.slice(0, firstUpcoming).filter((e) =>
      ["completed", "closed"].includes(e.status),
    ).length;
    // This is the bug, stated as a property of the input: without a partition,
    // 17 of the 32 cards a reader scrolls past are games already over.
    expect(finishedAbove).toBe(17);
  });

  test("CENSUS: the real payload carries no live row, so live arms are synthetic", () => {
    const live = REAL_EVENTS.filter(
      (e) => !["completed", "closed", "scheduled"].includes(e.status),
    );
    expect(live).toEqual([]);
  });

  test("CONTROL: CAPTURED_AT really is the corpus's own instant (#3211)", () => {
    // Every count in this file is read at this clock, so the clock has to be
    // the one the endpoint was called at — after the newest result, before the
    // soonest fixture. Derived from the corpus, so it cannot drift into a
    // number that merely happens to make the suite green.
    const newestFinished = Math.max(
      ...REAL_EVENTS.filter((e) => e.status === "completed").map((e) =>
        new Date(e.completed_at ?? e.commence_time).getTime(),
      ),
    );
    const soonestScheduled = Math.min(
      ...REAL_EVENTS.filter((e) => e.status === "scheduled").map((e) =>
        new Date(e.commence_time).getTime(),
      ),
    );
    expect(CAPTURED_AT).toBeGreaterThan(newestFinished);
    expect(CAPTURED_AT).toBeLessThan(soonestScheduled);
  });
});

describe("ux/1058 · the rule over the real payload", () => {
  const sections = buildLeagueSections(REAL_EVENTS);

  test("emits Upcoming then Finished, and no empty live section", () => {
    expect(sections.map((s) => s.key)).toEqual(["upcoming", "finished"]);
    expect(sections.map((s) => s.title)).toEqual(["Upcoming", "Finished"]);
  });

  test("every card is kept — the partition loses nothing", () => {
    const rendered = sections.flatMap((s) => s.events);
    expect(rendered).toHaveLength(REAL_EVENTS.length);
    expect(new Set(ids(rendered))).toEqual(new Set(ids(REAL_EVENTS)));
  });

  test("counts split 15 upcoming / 17 finished", () => {
    expect(sections.map((s) => s.events.length)).toEqual([15, 17]);
  });

  test("NOT ONE finished game renders above an upcoming one", () => {
    const rendered = sections.flatMap((s) => s.events);
    const lastUpcoming = rendered.map((e) => e.status).lastIndexOf("scheduled");
    const firstFinished = rendered.findIndex((e) =>
      ["completed", "closed"].includes(e.status),
    );
    expect(firstFinished).toBeGreaterThan(lastUpcoming);
    // …and concretely: the reader's first card is a game still to play.
    expect(rendered[0].status).toBe("scheduled");
  });

  test("upcoming runs soonest-first", () => {
    const t = sections[0].events.map((e) => new Date(e.commence_time).getTime());
    expect([...t].sort((a, b) => a - b)).toEqual(t);
  });

  test("finished runs most-recent-first, on completed_at", () => {
    const finished = sections[1].events;
    // The preference is exercised by real data, not only by a synthetic row.
    expect(finished.every((e) => Boolean(e.completed_at))).toBe(true);
    const t = finished.map((e) => new Date(e.completed_at as string).getTime());
    expect([...t].sort((a, b) => b - a)).toEqual(t);
  });
});

// ───────────────────────────────────────────────────────────────────────────
// B · the shared authority — SYNTHETIC, because the corpus has no live row
// ───────────────────────────────────────────────────────────────────────────
describe("ux/1058 · the bucket comes from eventState, not from this module", () => {
  // #3016 — the paused rows in this block carry a LAST SCORE: a match stopped
  // mid-play, the rain delay CERT-786 was written for, which still renders at the
  // top. A paused row with no score is #3016's and draws below Upcoming; its arms
  // are in the #3016 block at the end of this file.
  test("a suspended match is LIVE inside sport length (#14177) and never says Live & Paused", () => {
    const sections = buildLeagueSections([
      scored(ev(1, "suspended" as EventStatus, "2026-09-04T11:00:00Z"), 3, 2),
      ev(2, "completed", "2026-09-03T01:00:00Z", "2026-09-03T03:00:00Z"),
    ]);
    expect(sections.map((s) => s.key)).toEqual(["live", "finished"]);
    expect(ids(sections[0].events)).toEqual([1]);
    expect(ids(sections[1].events)).toEqual([2]);
  });

  test("the live heading always says Live Now (#14177 / 520: A Rule 1)", () => {
    const paused = buildLeagueSections([
      scored(ev(1, "suspended" as EventStatus, "2026-09-04T11:00:00Z"), 3, 2),
    ]);
    expect(paused[0].title).toBe("Live Now");
    const playing = buildLeagueSections([ev(1, "live" as EventStatus, "2026-09-04T01:00:00Z")]);
    expect(playing[0].title).toBe("Live Now");
  });

  test("#3211 / #14177: a scheduled row past grace stays live inside sport length and files finished past it", () => {
    const sections = buildLeagueSections([
      ev(1, "scheduled", "2026-09-02T00:00:00Z"),
      ev(2, "scheduled", "2026-09-05T00:00:00Z"),
    ]);
    expect(sections.map((s) => s.key)).toEqual(["upcoming", "finished"]);
    expect(ids(sections[0].events)).toEqual([2]);
    expect(ids(sections[1].events)).toEqual([1]);
  });

  test("#3211: the boundary is the grace, asserted from BOTH sides", () => {
    const kickoff = new Date("2026-09-04T12:00:00Z").getTime();
    const justInside = kickoff + 2 * 60 * 60 * 1000 - 60_000;
    const justOutside = kickoff + 2 * 60 * 60 * 1000 + 60_000;
    const pastSportLength = kickoff + 7 * 60 * 60 * 1000;
    const row = [ev(1, "scheduled", "2026-09-04T12:00:00Z")];

    expect(buildLeagueSections(row, justInside).map((s) => s.key)).toEqual([
      "upcoming",
    ]);
    // Inside tennis 6h sport length without a result -> sits under Live Now (#14177 Rule 3).
    expect(buildLeagueSections(row, justOutside).map((s) => s.key)).toEqual([
      "live",
    ]);
    expect(buildLeagueSections(row, pastSportLength).map((s) => s.key)).toEqual([
      "finished",
    ]);
  });

  test("#3211: a LIVE row is unaffected, however long it has been running", () => {
    // The control that keeps the arm above from being a rule about elapsed time
    // rather than about the `scheduled` word. A five-set match is still live.
    const sections = buildLeagueSections(
      [ev(1, "live" as EventStatus, "2026-09-04T06:00:00Z")],
      new Date("2026-09-04T14:00:00Z").getTime(),
    );
    expect(sections.map((s) => s.key)).toEqual(["live"]);
    expect(sections[0].title).toBe("Live Now");
  });

  test("an unrecognised status is UPCOMING, never Finished", () => {
    // `as unknown as` because these are deliberately OUTSIDE `EventStatus` —
    // that is the point of the arm: an unrecognised status must land in
    // upcoming rather than being read as a result.
    for (const status of ["postponed", "", "wat"] as unknown as EventStatus[]) {
      expect(sectionKeys([ev(1, status, "2026-09-09T01:00:00Z")])).toEqual(["upcoming"]);
    }
  });

  test("live sits above upcoming, which sits above finished", () => {
    expect(
      sectionKeys([
        ev(1, "completed", "2026-09-01T00:00:00Z", "2026-09-01T02:00:00Z"),
        ev(2, "scheduled", "2026-09-09T00:00:00Z"),
        ev(3, "live" as EventStatus, "2026-09-04T00:00:00Z"),
      ]),
    ).toEqual(["live", "upcoming", "finished"]);
  });
});

// ───────────────────────────────────────────────────────────────────────────
// C · ordering, purity, degenerate input
// ───────────────────────────────────────────────────────────────────────────
describe("ux/1058 · ordering and purity", () => {
  test("the caller's array is not sorted in place", () => {
    const input = [
      ev(1, "scheduled", "2026-09-09T00:00:00Z"),
      ev(2, "scheduled", "2026-09-05T00:00:00Z"),
    ];
    const before = ids(input);
    buildLeagueSections(input);
    expect(ids(input)).toEqual(before);
  });

  test("an empty bucket emits no section, and no input emits nothing", () => {
    expect(sectionKeys([ev(1, "scheduled", "2026-09-09T00:00:00Z")])).toEqual(["upcoming"]);
    expect(buildLeagueSections([])).toEqual([]);
  });

  test("equal times keep payload order — seven US Open fixtures share one slot", () => {
    const same = "2026-09-05T15:00:00Z";
    const input = [7, 6, 5, 4, 3, 2, 1].map((n) => ev(n, "scheduled", same));
    expect(ids(buildLeagueSections(input)[0].events)).toEqual([7, 6, 5, 4, 3, 2, 1]);
    // And the real payload's own seven-way tie is untouched by the sort.
    const tied = REAL_EVENTS.filter((e) => e.commence_time === "2026-09-05T15:00:00+00:00");
    expect(tied.length).toBeGreaterThan(1);
    const upcoming = buildLeagueSections(REAL_EVENTS)[0].events;
    expect(ids(upcoming.filter((e) => e.commence_time === "2026-09-05T15:00:00+00:00"))).toEqual(
      ids(tied),
    );
  });

  test("an undated row sorts LAST rather than scattering, in both directions", () => {
    const up = buildLeagueSections([
      ev(1, "scheduled", "" as unknown as string),
      ev(2, "scheduled", "2026-09-09T00:00:00Z"),
    ])[0];
    expect(ids(up.events)).toEqual([2, 1]);

    const fin = buildLeagueSections([
      ev(3, "completed", "" as unknown as string, null),
      ev(4, "completed", "2026-09-03T00:00:00Z", "2026-09-03T02:00:00Z"),
    ])[0];
    expect(ids(fin.events)).toEqual([4, 3]);
  });

  test("finished prefers completed_at over commence_time", () => {
    // 5 started FIRST but finished LAST, so it must render first.
    const sections = buildLeagueSections([
      ev(6, "completed", "2026-09-03T20:00:00Z", "2026-09-03T21:00:00Z"),
      ev(5, "completed", "2026-09-03T10:00:00Z", "2026-09-03T23:00:00Z"),
    ]);
    expect(ids(sections[0].events)).toEqual([5, 6]);
  });

  test("a finished row with no completed_at falls back to commence_time", () => {
    const sections = buildLeagueSections([
      ev(7, "completed", "2026-09-03T10:00:00Z", null),
      ev(8, "completed", "2026-09-03T20:00:00Z", null),
    ]);
    expect(ids(sections[0].events)).toEqual([8, 7]);
  });
});

// ───────────────────────────────────────────────────────────────────────────
// D · #3246 — the sentence over the sections
//
// `leagueSubtitle` is an ADDITION, so as in section A "revert to the parent" is
// a collection error rather than a red arm; the rendered half has the genuine
// red arm and lives in
// `__tests__/capture/leagueSubtitlePromisesSections3246.test.tsx`. The arms here
// are the counter-cases: each bucket empty in turn, and the exhaustive map from
// composition to sentence.
// ───────────────────────────────────────────────────────────────────────────
describe("ux/1282 · #3246 the subtitle names only what is there", () => {
  const LIVE_AND_UPCOMING = "Win probabilities for live and upcoming games.";
  const FINISHED_BELOW = "Finished games below.";

  const subtitleFor = (events: Event[]) => leagueSubtitle(buildLeagueSections(events));

  const finished = () => ev(1, "completed", "2026-09-03T10:00:00Z", "2026-09-03T12:00:00Z");
  const upcoming = () => ev(2, "scheduled", "2026-09-09T00:00:00Z");
  const live = () => ev(3, "live" as EventStatus, "2026-09-04T12:00:00Z");

  test("no finished game, no promise of one — the soccer arm of #3246", () => {
    expect(subtitleFor([upcoming()])).toBe(LIVE_AND_UPCOMING);
  });

  test("no game still to play, no claim of one", () => {
    expect(subtitleFor([finished()])).toBe(FINISHED_BELOW);
  });

  test("both buckets, both sentences, in the order they are rendered", () => {
    expect(subtitleFor([finished(), upcoming()])).toBe(
      `${LIVE_AND_UPCOMING} ${FINISHED_BELOW}`,
    );
  });

  test("a live-only league is described by the same first sentence", () => {
    // Live and upcoming share a clause because they render as one promise: a
    // game you can still watch or still wait for.
    expect(subtitleFor([live()])).toBe(LIVE_AND_UPCOMING);
    expect(subtitleFor([live(), finished()])).toBe(
      `${LIVE_AND_UPCOMING} ${FINISHED_BELOW}`,
    );
  });

  test("nothing to describe is the empty string, not a sentence about nothing", () => {
    expect(leagueSubtitle([])).toBe("");
    expect(subtitleFor([])).toBe("");
  });

  test("the real payload's own composition still earns both clauses", () => {
    expect(subtitleFor(REAL_EVENTS)).toBe(`${LIVE_AND_UPCOMING} ${FINISHED_BELOW}`);
  });

  test("BINDING: the sentence and the sections agree over all eight compositions", () => {
    // Exhaustive rather than illustrative: three buckets, present or absent,
    // and the claim is read back off `sections` — the value the page renders —
    // never off the events that were handed in.
    for (const mask of [0, 1, 2, 3, 4, 5, 6, 7]) {
      const events: Event[] = [];
      if (mask & 1) events.push(live());
      if (mask & 2) events.push(upcoming());
      if (mask & 4) events.push(finished());
      const sections = buildLeagueSections(events);
      const sentence = leagueSubtitle(sections);
      const keys = sections.map((s) => s.key);
      expect(sentence.includes(FINISHED_BELOW)).toBe(keys.includes("finished"));
      expect(sentence.includes(LIVE_AND_UPCOMING)).toBe(
        keys.includes("live") || keys.includes("upcoming"),
      );
    }
  });

  test("a section with a heading and no cards promises nothing", () => {
    // `buildLeagueSections` never emits one, so this is the invariant NOT being
    // borrowed: the sentence is decided by cards, not by the key alone, and a
    // future caller that assembles its own sections cannot print a promise over
    // an empty heading.
    expect(leagueSubtitle([{ key: "finished", title: "Finished", events: [] }])).toBe("");
    expect(
      leagueSubtitle([
        { key: "upcoming", title: "Upcoming", events: [upcoming()] },
        { key: "finished", title: "Finished", events: [] },
      ]),
    ).toBe(LIVE_AND_UPCOMING);
  });
});

// ───────────────────────────────────────────────────────────────────────────
// E · #3016 — a row that says nothing about the game sits below Upcoming
// ───────────────────────────────────────────────────────────────────────────
describe("#3016 · the page opens on games on now or still to play", () => {
  /** `GET /api/events?sport=soccer_other&limit=50`, production 2026-11-08 05:07Z. */
  const READ_AT = new Date("2026-11-08T05:07:00Z").getTime();
  const at = (events: Event[], now: number = READ_AT) => buildLeagueSectionsAt(events, now);
  const soccer = (id: number, status: EventStatus, kickoff: string): Event =>
    ({ ...ev(id, status, kickoff), sport: "soccer_other" }) as Event;
  const SUSPENDED = "suspended" as EventStatus;
  const LIVE = "live" as EventStatus;

  // The head of that read, in its own order (kickoff ascending): suspended rows
  // that kicked off 3-5 h earlier and report nothing, then games being played,
  // then games still to play. Ids are the production rows.
  const SPECIMEN: Event[] = [
    soccer(15336024, SUSPENDED, "2026-11-08T00:00:00+00:00"), // LA Galaxy @ Real Salt Lake
    soccer(15341389, SUSPENDED, "2026-11-08T00:00:00+00:00"), // Miami FC @ Louisville City FC
    soccer(15336159, SUSPENDED, "2026-11-08T00:30:00+00:00"), // CR Brasil @ Náutico
    soccer(15336539, SUSPENDED, "2026-11-08T02:00:00+00:00"), // Sporting FC @ LD Alajuelense
    soccer(15341411, LIVE, "2026-11-08T02:30:00+00:00"), // Colorado Springs @ New Mexico United
    soccer(15336297, LIVE, "2026-11-08T04:00:00+00:00"), // Consadole Sapporo @ Vanraure Hachinohe
    soccer(15340272, LIVE, "2026-11-08T05:00:00+00:00"), // Yongin FC @ Suwon Bluewings
    soccer(15336300, "scheduled", "2026-11-08T06:00:00+00:00"), // Ventforet Kōfu @ Vegalta Sendai
    soccer(15340273, "scheduled", "2026-11-08T07:30:00+00:00"), // Chungnam Asan @ Paju Frontier
  ];

  test("CONTROL: silent inside 4h joins live; silent past 4h files finished (#14177)", () => {
    const liveBucket = SPECIMEN.filter((e) => leagueSectionKey(e, READ_AT) === "live");
    expect(ids(liveBucket)).toEqual([15336539, 15341411, 15336297, 15340272]);
  });

  test("THE SHIP: silent soccer games past 4h file under Finished; silent inside 4h sit in Live Now (#14177)", () => {
    const sections = at(SPECIMEN);
    expect(sections.map((s) => s.key)).toEqual(["live", "upcoming", "finished"]);
    expect(sections[0].title).toBe("Live Now");
    // 15336539 (02:00Z, 3.1h past kickoff) is inside soccer's 4h length; the 3 live games + 15336539 sit in Live Now.
    expect(ids(sections[0].events)).toEqual([15336539, 15341411, 15336297, 15340272]);
    expect(ids(sections[1].events)).toEqual([15336300, 15340273]);
    expect(ids(sections[2].events)).toEqual([15336159, 15336024, 15341389]);
  });

  test("with nothing live, silent games within 4h still sit in Live Now", () => {
    const sections = at(SPECIMEN.filter((e) => e.status !== "live"));
    expect(sections.map((s) => s.key)).toEqual(["live", "upcoming", "finished"]);
    expect(ids(sections[0].events)).toEqual([15336539]);
  });

  test("every card is kept: the split moves cards and loses none", () => {
    const rendered = at(SPECIMEN).flatMap((s) => s.events);
    expect(rendered).toHaveLength(SPECIMEN.length);
    expect(new Set(ids(rendered))).toEqual(new Set(ids(SPECIMEN)));
  });

  test("finished silent rows run most-recent-kickoff-first", () => {
    const finished = at(SPECIMEN).find((s) => s.key === "finished");
    expect(ids(finished?.events ?? [])).toEqual([15336159, 15336024, 15341389]);
  });

  test("CONTROL: a paused match with source stoppage stays at the top under Live Now (#14177)", () => {
    const rainDelay = scored(
      { ...soccer(1, SUSPENDED, "2026-11-08T03:00:00+00:00"), espn: { period: "Rain Delay" } } as Event,
      3,
      2,
    );
    const sections = at([...SPECIMEN, rainDelay]);
    expect(sections[0].key).toBe("live");
    expect(sections[0].title).toBe("Live Now");
    expect(ids(sections[0].events)).toContain(1);
    expect(ids(sections.find((s) => s.key === "finished")?.events ?? [])).not.toContain(1);
  });

  test("one side's score past sport length reports as unreported when past 4h", () => {
    const half = { ...soccer(2, SUSPENDED, "2026-11-08T00:00:00+00:00"), home_score: 1 } as Event;
    expect(startedWithNothingToShow(half, READ_AT)).toBe(true);
    const recentHalf = { ...soccer(2, SUSPENDED, "2026-11-08T03:00:00+00:00"), home_score: 1 } as Event;
    expect(startedWithNothingToShow(recentHalf, READ_AT)).toBe(false);
  });

  test("the BUCKET respects sport max duration: <=4h live, >4h finished (#14177)", () => {
    expect(leagueSectionKey(SPECIMEN[3], READ_AT)).toBe("live"); // 3.1h
    expect(leagueSectionKey(SPECIMEN[0], READ_AT)).toBe("finished"); // 5.1h
    expect(startedWithNothingToShow(SPECIMEN[3], READ_AT)).toBe(false);
  });

  test("a live row is never moved, with or without a score", () => {
    for (const row of SPECIMEN.filter((e) => e.status === LIVE)) {
      expect(startedWithNothingToShow(row, READ_AT)).toBe(false);
    }
  });

  test("the server's hold outranks the clock (#9634), in both directions", () => {
    const held = {
      ...soccer(3, "scheduled", "2026-11-08T01:00:00+00:00"),
      started_without_result: false,
    } as Event;
    expect(at([held]).map((s) => s.key)).toEqual(["upcoming"]);
    expect(at([{ ...held, started_without_result: true } as Event]).map((s) => s.key)).toEqual([
      "finished",
    ]);
  });

  test("a served started_without_result inside 4h stays under Live Now (#14177 Rule 3)", () => {
    const servedTrue = {
      ...soccer(5, "scheduled", "2026-11-08T04:37:00+00:00"),
      started_without_result: true,
    } as Event;
    expect(at([servedTrue]).map((s) => s.key)).toEqual(["live"]);
  });

  test("CONTROL: a venue-graded row is Finished before this split is asked (#7112)", () => {
    const graded = {
      ...soccer(4, SUSPENDED, "2026-11-08T00:00:00+00:00"),
      venue_settled: true,
      venue_settled_result: "Real Salt Lake",
    } as Event;
    expect(at([graded]).map((s) => s.key)).toEqual(["finished"]);
  });
});
