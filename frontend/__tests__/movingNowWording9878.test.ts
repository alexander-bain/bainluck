// "Moving now" (#9878): what the website prints for a move, and what it refuses
// to print. The server decides what counts as a move. These tests hold the two
// promises the website makes on top of that: the words always agree with the
// two numbers, and a body it cannot read is an error, never "nothing moved".

import {
  describeEarlier,
  describeMove,
  describeRipples,
  fetchBreakingRipples,
  isRippleMove,
  moveSubject,
  readBreakingRipples,
  readMoveAloud,
  spanLabel,
  type RippleMove,
} from "@/lib/moves/ripples";

function move(changes: Partial<RippleMove> = {}): RippleMove {
  return {
    market_id: 101,
    outcome_id: 1001,
    title: "League champion",
    outcome: "Harbor City",
    before_percent: 30,
    now_percent: 52,
    points: 22,
    window_hours: 6,
    tag: "Surging",
    ...changes,
  };
}

function story(changes: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    key: "k1",
    tag: "Surging",
    link: "team",
    label: "Harbor City",
    lead: move(),
    ripples: [move({ market_id: 102, outcome_id: 1002, title: "Division winner", before_percent: 45, now_percent: 60, points: 15 })],
    ...changes,
  };
}

describe("the words for a move", () => {
  it.each([
    [1, "Last hour"],
    [6, "Last 6 hours"],
    [24, "Last day"],
    [48, "Last 2 days"],
    [12, "Last 12 hours"],
  ])("names a span of %i hours", (hours, label) => {
    expect(spanLabel(hours)).toBe(label);
  });

  it.each([
    [22, 6, "Up 22 points in the last 6 hours"],
    [-15, 24, "Down 15 points in the last day"],
    [1, 1, "Up 1 point in the last hour"],
    [-1, 6, "Down 1 point in the last 6 hours"],
  ])("says %i over %i hours as a sentence", (points, hours, sentence) => {
    expect(describeMove({ points, window_hours: hours })).toBe(sentence);
  });

  it("prints no sign, currency or decimal for a move", () => {
    for (const points of [-40, -7, -1, 1, 5, 22, 64]) {
      for (const hours of [1, 6, 24]) {
        const sentence = describeMove({ points, window_hours: hours });
        expect(sentence).not.toMatch(/[+\-−$.]/);
        expect(sentence).not.toMatch(/odds|price|bet|line\b/i);
      }
    }
  });

  it.each([
    ["Harbor City", "Harbor City"],
    ["  Harbor City  ", "Harbor City"],
    ["Yes", null],
    ["no", null],
    ["", null],
    ["Yesenia Park", "Yesenia Park"],
    ["Nolan Rivers", "Nolan Rivers"],
  ])("reads the outcome %j as the subject %j", (outcome, subject) => {
    expect(moveSubject({ title: "t", outcome })).toBe(subject);
  });

  it("counts the related markets and never says why they moved", () => {
    expect(describeRipples({ ripples: [], label: "Harbor City", link: "team" })).toBeNull();
    expect(describeRipples({ ripples: [move()], label: "Harbor City", link: "team" })).toBe(
      "Harbor City: 1 related market also moved",
    );
    expect(describeRipples({ ripples: [move(), move()], label: "Dana Whitlock", link: "subject" })).toBe(
      "Dana Whitlock: 2 related markets also moved",
    );
    expect(describeRipples({ ripples: [move(), move()], label: null, link: "event" })).toBe(
      "2 related markets also moved",
    );
  });

  it("does not repeat a name the card already prints above the fold", () => {
    const lead = move({ outcome: "Harbor City" });
    expect(describeRipples({ ripples: [move()], label: "Harbor City", link: "team", lead })).toBe(
      "1 related market also moved",
    );
    expect(
      describeRipples({ ripples: [move(), move()], label: "  harbor   CITY ", link: "subject", lead }),
    ).toBe("2 related markets also moved");
  });

  it("keeps the name when the card does not print it", () => {
    // A yes-or-no lead prints no name, so this line is the only place that
    // says what joins the markets.
    const yesOrNo = move({ title: "Will Harbor City reach the final?", outcome: "Yes" });
    expect(describeRipples({ ripples: [move()], label: "Harbor City", link: "team", lead: yesOrNo })).toBe(
      "Harbor City: 1 related market also moved",
    );
    // A longer name that only starts the same is a different name.
    const another = move({ outcome: "Harbor City Reserves" });
    expect(describeRipples({ ripples: [move()], label: "Harbor City", link: "team", lead: another })).toBe(
      "Harbor City: 1 related market also moved",
    );
  });

  it("always names the league, which no card prints", () => {
    const lead = move({ outcome: "Coastal League" });
    expect(describeRipples({ ripples: [move()], label: "Coastal League", link: "league", lead })).toBe(
      "1 other Coastal League market moved at the same time",
    );
  });

  it("does not call markets related when only the league and the timing join them", () => {
    expect(describeRipples({ ripples: [move()], label: "Coastal League", link: "league" })).toBe(
      "1 other Coastal League market moved at the same time",
    );
    expect(describeRipples({ ripples: [move(), move(), move()], label: null, link: "league" })).toBe(
      "3 other markets moved at the same time",
    );
  });

  it("never gives a cause", () => {
    for (const link of ["event", "team", "subject", "league", null] as const) {
      for (const label of ["Harbor City", null]) {
        const heading = describeRipples({ ripples: [move(), move()], label, link });
        expect(heading).not.toMatch(/because|after|due to|thanks to|on news|caused|driven|following/i);
      }
    }
  });
});

describe("the number a reversal is turning back toward", () => {
  // 40 a day ago, 58 this morning, 41 now.
  const fall = move({
    before_percent: 58,
    now_percent: 41,
    points: -17,
    window_hours: 6,
    tag: "Reversing",
    earlier_percent: 40,
    earlier_hours: 24,
  });

  it.each([
    [24, "Was 40% a day ago"],
    [12, "Was 40% 12 hours ago"],
    [48, "Was 40% 2 days ago"],
    [72, "Was 40% 3 days ago"],
  ])("dates it %i hours back", (hours, line) => {
    expect(describeEarlier({ ...fall, earlier_hours: hours })).toBe(line);
  });

  it("words a rise that undoes a fall the same way", () => {
    const rise = move({
      before_percent: 42,
      now_percent: 51,
      points: 9,
      window_hours: 1,
      tag: "Reversing",
      earlier_percent: 60,
      earlier_hours: 6,
    });
    expect(describeEarlier(rise)).toBe("Was 60% 6 hours ago");
  });

  it.each([
    ["a plain rise", { tag: "Surging" }],
    ["a plain fall", { tag: "Plunging" }],
    ["no earlier number", { earlier_percent: null }],
    ["no earlier span", { earlier_hours: null }],
    ["neither", { earlier_percent: undefined, earlier_hours: undefined }],
    ["a span no longer than the move's own", { earlier_hours: 6 }],
    ["a shorter span", { earlier_hours: 1 }],
    ["a number that shows it was falling all along", { earlier_percent: 70 }],
    ["a number equal to where the fall began", { earlier_percent: 58 }],
    ["a fraction", { earlier_percent: 40.5 }],
    ["text", { earlier_percent: "40" }],
    ["a number over 100", { earlier_percent: 140 }],
    ["a negative number", { earlier_percent: -3 }],
    ["a fractional span", { earlier_hours: 24.5 }],
    ["a span of zero", { earlier_hours: 0 }],
    ["a span sent as text", { earlier_hours: "24" }],
  ])("prints nothing for %s", (_name, changes) => {
    expect(describeEarlier({ ...fall, ...(changes as object) } as RippleMove)).toBeNull();
  });

  it("for a rise, the earlier number has to be above where the rise began", () => {
    const rise = move({
      before_percent: 42,
      now_percent: 51,
      points: 9,
      window_hours: 1,
      tag: "Reversing",
      earlier_hours: 6,
    });
    expect(describeEarlier({ ...rise, earlier_percent: 30 })).toBeNull();
    expect(describeEarlier({ ...rise, earlier_percent: 42 })).toBeNull();
    expect(describeEarlier({ ...rise, earlier_percent: 43 })).toBe("Was 43% 6 hours ago");
  });

  it("is read aloud after the move, and only for a reversal", () => {
    expect(readMoveAloud(fall)).toBe(
      "League champion, Harbor City: 58% to 41%. Down 17 points in the last 6 hours. It was 40% a day ago.",
    );
    expect(readMoveAloud(move())).toBe(
      "League champion, Harbor City: 30% to 52%. Up 22 points in the last 6 hours.",
    );
    expect(readMoveAloud({ ...fall, earlier_percent: 70 })).toBe(
      "League champion, Harbor City: 58% to 41%. Down 17 points in the last 6 hours.",
    );
  });

  it("prints no sign, currency, decimal or cause", () => {
    for (const hours of [12, 24, 48]) {
      const line = describeEarlier({ ...fall, earlier_hours: hours }) ?? "";
      expect(line).not.toMatch(/[+\-−$.]/);
      expect(line).not.toMatch(/because|after|due to|caused|driven|following|odds|price|bet/i);
    }
  });

  it("a move with a bad earlier number is still printed, without the line", () => {
    const read = readBreakingRipples({
      storylines: [story({ tag: "Reversing", lead: { ...fall, earlier_percent: "40" } })],
    });
    expect(read.storylines).toHaveLength(1);
    expect(read.storylines[0].lead.now_percent).toBe(41);
    expect(describeEarlier(read.storylines[0].lead)).toBeNull();
  });

  it("a good earlier number survives the read", () => {
    const read = readBreakingRipples({ storylines: [story({ tag: "Reversing", lead: fall })] });
    expect(describeEarlier(read.storylines[0].lead)).toBe("Was 40% a day ago");
  });
});

describe("which rows may be printed", () => {
  it("accepts a row whose numbers agree", () => {
    expect(isRippleMove(move())).toBe(true);
    expect(isRippleMove(move({ before_percent: 60, now_percent: 45, points: -15, tag: "Plunging" }))).toBe(true);
    expect(isRippleMove(move({ before_percent: 0, now_percent: 100, points: 100 }))).toBe(true);
  });

  it.each([
    ["points disagree with the two numbers", { points: 21 }],
    ["points have the wrong sign", { points: -22 }],
    ["no move at all", { before_percent: 52, points: 0 }],
    // 0.75 - 0.25 is exactly 0.5, so only the whole-number rule can refuse it.
    ["a fraction where a whole percent belongs", { before_percent: 0.25, now_percent: 0.75, points: 0.5 }],
    ["a half percent", { before_percent: 30.5, now_percent: 52.5, points: 22 }],
    ["a percent above 100", { now_percent: 152, points: 122 }],
    ["a percent below zero", { before_percent: -3, points: 55 }],
    ["a tag the page has no word for", { tag: "Exploding" }],
    ["an empty title", { title: "   " }],
    ["a title that is not text", { title: 7 }],
    ["an outcome that is not text", { outcome: null }],
    ["a span of zero hours", { window_hours: 0 }],
    ["a span that is not a whole number", { window_hours: 1.5 }],
    ["a market id that is not a number", { market_id: "101" }],
    ["a percent sent as text", { now_percent: "52" }],
  ])("refuses a row with %s", (_why, changes) => {
    expect(isRippleMove({ ...move(), ...changes })).toBe(false);
  });

  it.each([null, undefined, 3, "text", []])("refuses %j outright", (value) => {
    expect(isRippleMove(value)).toBe(false);
  });
});

describe("reading the answer", () => {
  it("keeps a good storyline as sent", () => {
    const read = readBreakingRipples({
      storylines: [story()],
      generated_at: "2026-07-01T18:00:00+00:00",
      considered: { markets: 60, outcomes: 80, moves: 2 },
    });
    expect(read.storylines).toHaveLength(1);
    expect(read.storylines[0].lead.title).toBe("League champion");
    expect(read.storylines[0].ripples.map((r) => r.title)).toEqual(["Division winner"]);
    expect(read.storylines[0].link).toBe("team");
    expect(read.storylines[0].label).toBe("Harbor City");
    expect(read.generated_at).toBe("2026-07-01T18:00:00+00:00");
    expect(read.considered).toEqual({ markets: 60, outcomes: 80, moves: 2 });
  });

  it.each([null, undefined, 7, "storylines", [], {}, { storylines: null }, { storylines: {} }, { storylines: "none" }, { error: "boom" }])(
    "throws on a body that is not an answer: %j",
    (body) => {
      expect(() => readBreakingRipples(body)).toThrow(/Moving now/);
    },
  );

  it("an honest empty answer is empty, not an error", () => {
    expect(readBreakingRipples({ storylines: [] }).storylines).toEqual([]);
  });

  it("drops a storyline whose lead cannot be printed, and keeps its neighbours", () => {
    const read = readBreakingRipples({
      storylines: [story({ key: "bad", lead: move({ points: 21 }) }), story({ key: "good" }), null, "text"],
    });
    expect(read.storylines.map((s) => s.key)).toEqual(["good"]);
  });

  it("drops one bad related market and keeps the rest of the storyline", () => {
    const read = readBreakingRipples({
      storylines: [
        story({
          ripples: [
            move({ market_id: 102, points: 99 }),
            move({ market_id: 103, title: "Best record", before_percent: 40, now_percent: 49, points: 9 }),
            "text",
          ],
        }),
      ],
    });
    expect(read.storylines[0].ripples.map((r) => r.market_id)).toEqual([103]);
  });

  it("takes the tag from the lead, so the chip and the numbers cannot disagree", () => {
    const read = readBreakingRipples({
      storylines: [story({ tag: "Surging", lead: move({ before_percent: 60, now_percent: 45, points: -15, tag: "Plunging" }) })],
    });
    expect(read.storylines[0].tag).toBe("Plunging");
  });

  it("fills what is missing without inventing a claim", () => {
    const read = readBreakingRipples({
      storylines: [story({ key: "", link: "rumour", label: "   ", ripples: "none" })],
    });
    expect(read.storylines[0]).toMatchObject({ key: "m101", link: null, label: null, ripples: [] });
    expect(read.generated_at).toBe("");
    expect(read.considered).toEqual({ markets: 0, outcomes: 0, moves: 0 });
  });
});

describe("asking the server", () => {
  const realFetch = global.fetch;
  afterEach(() => {
    global.fetch = realFetch;
  });

  function answer(status: number, body: unknown): jest.Mock {
    const mock = jest.fn().mockResolvedValue({
      ok: status >= 200 && status < 300,
      status,
      json: async () => body,
    });
    global.fetch = mock as unknown as typeof fetch;
    return mock;
  }

  it("asks the Moving now address with the limit", async () => {
    const mock = answer(200, { storylines: [story()] });
    const read = await fetchBreakingRipples(4);
    expect(read.storylines).toHaveLength(1);
    expect(String(mock.mock.calls[0][0])).toMatch(/\/api\/market-moves\/ripples\?limit=4$/);
  });

  it.each([503, 500, 404, 429])("a %i answer is an error, not an empty strip", async (status) => {
    answer(status, { storylines: [] });
    await expect(fetchBreakingRipples()).rejects.toThrow(String(status));
  });

  it("a 200 with the wrong shape is an error too", async () => {
    answer(200, { detail: "Moving now is unavailable" });
    await expect(fetchBreakingRipples()).rejects.toThrow(/Moving now/);
  });
});
