import { generateMetadata } from "@/app/guess/shared/page";
import {
  buildGuessShareMetadata,
  cutToHalfSentence,
  DEFAULT_GUESS_TITLE,
  fetchPackForMetadata,
  GUESS_SHARE_ALT,
  GUESS_SHARE_IMAGE,
  maxPackScore,
  parseChallengeParams,
  pickPreviewSubjects,
  PLAIN_GUESS_DESCRIPTION,
} from "@/lib/guess/sharePreview";
import type { GamePack, PackCard } from "@/lib/guess/types";

function makeSideCard(
  id: string,
  topic: string,
  short: string,
): PackCard {
  return {
    id,
    kind: "side",
    flavor: "side",
    ours: false,
    topic,
    emoji: "🎯",
    prompt: `Prompt for ${short}`,
    short,
    context: "Plain context sentence.",
    extras: ["⭐", "✨"],
    answer: 62,
  };
}

function makePack(cards: PackCard[], id = "2024-06-15"): GamePack {
  return {
    id,
    code: "d1",
    asOf: "Jun 15, 2024",
    perRound: 5,
    steps: [
      { name: "Easy", how: "Tap" },
      { name: "Medium", how: "Tap" },
      { name: "Hard", how: "Slide" },
    ],
    topics: ["Odd stuff", "Stars", "Sports"],
    cards,
  };
}

// 15 cards -> 10 side cards (max 10 each = 100) + 5 chance cards (max 20 each = 100) -> max 200
function makeStandard15Pack(): GamePack {
  const cards: PackCard[] = [
    makeSideCard("c1", "Odd stuff", "Brady runs for president"),
    makeSideCard("c2", "Sports", "McIlroy wins the Open"),
    makeSideCard("c3", "Stars", "Hathaway wins an Oscar"),
    makeSideCard("c4", "Odd stuff", "No magnitude 8 earthquake"),
    makeSideCard("c5", "Sports", "Oilers win Stanley Cup"),
    ...Array.from({ length: 5 }, (_, i) => makeSideCard(`s${i}`, "Stars", `Star pick one ${i}`)),
    ...Array.from({ length: 5 }, (_, i) => ({
      id: `ch${i}`,
      kind: "chance" as const,
      flavor: "straight" as const,
      ours: false,
      topic: "Odd stuff",
      emoji: "🌍",
      prompt: `Chance prompt ${i}`,
      short: `Chance item ${i}`,
      context: "Context.",
      extras: ["🌐", "🔭"],
      answer: 45,
      sources: "public probabilities",
    })),
  ];
  return makePack(cards);
}

describe("#14649 /guess dynamic share words (639: A + 641: C)", () => {
  const origFetch = global.fetch;

  afterEach(() => {
    global.fetch = origFetch;
    jest.restoreAllMocks();
  });

  test("cutToHalfSentence applies final weekend rule: 1-2 cap name words + lowercase verb + optional prep", () => {
    expect(cutToHalfSentence("Brady runs for president")).toBe("Brady runs for\u2026");
    expect(cutToHalfSentence("Hathaway wins an Oscar")).toBe("Hathaway wins\u2026");
    expect(cutToHalfSentence("McIlroy wins the Open")).toBe("McIlroy wins\u2026");
    expect(cutToHalfSentence("Chiefs win in January")).toBe("Chiefs win in\u2026");
    expect(cutToHalfSentence("Taylor Swift is Spotify\u2019s number three")).toBe("Taylor Swift is\u2026");
    expect(cutToHalfSentence("The EU fines TikTok")).toBe("The EU fines\u2026");
    expect(cutToHalfSentence("The Times says \u201cWordle\u201d")).toBe("The Times says\u2026");
    expect(cutToHalfSentence("The FTC sues YouTube")).toBe("The FTC sues\u2026");
    expect(cutToHalfSentence("Will a team win")).toBeNull();
    expect(cutToHalfSentence("Messi retires")).toBeNull();
    expect(cutToHalfSentence("Bloomberg IPO")).toBeNull();
    expect(cutToHalfSentence("Yes")).toBeNull();
  });

  test("pickPreviewSubjects fills from another kept topic when a topic has none, keeps tab title default, and handles 1-topic packs", () => {
    const underThreeKept = makePack([
      makeSideCard("c1", "Odd stuff", "No magnitude 8 this year"),
      makeSideCard("c2", "Stars", "Hathaway wins an Oscar"),
      makeSideCard("c3", "Sports", "McIlroy wins the Open"),
    ]);
    const underPicked = pickPreviewSubjects(underThreeKept.cards);
    expect(underPicked?.halfSentences).toBeNull();
    const underMeta = buildGuessShareMetadata({ pack: underThreeKept });
    expect(underMeta.title).toBeUndefined();
    expect(underMeta.openGraph?.title).toBe(DEFAULT_GUESS_TITLE);
    expect(underMeta.twitter?.title).toBe(DEFAULT_GUESS_TITLE);

    const fillFromNonSports = makePack([
      makeSideCard("f1", "Odd stuff", "No magnitude 8 this year"),
      makeSideCard("f2", "Stars", "Hathaway wins an Oscar"),
      makeSideCard("f3", "Sports", "McIlroy wins the Open"),
      makeSideCard("f4", "Sports", "McGregor fights Holloway next"),
      makeSideCard("f5", "Stars", "Digger gets a best picture nomination"),
    ]);
    expect(pickPreviewSubjects(fillFromNonSports.cards)?.halfSentences).toEqual([
      "Hathaway wins\u2026",
      "McIlroy wins\u2026",
      "Digger gets\u2026",
    ]);

    const singleTopicPack = makePack([
      makeSideCard("s1", "Top pick", "The Odyssey: best picture"),
      makeSideCard("s2", "Top pick", "Brady runs for president"),
      makeSideCard("s3", "Top pick", "Hathaway wins an Oscar"),
      makeSideCard("s4", "Top pick", "McIlroy wins the Open"),
    ]);
    const singlePicked = pickPreviewSubjects(singleTopicPack.cards);
    expect(singlePicked?.halfSentences).toEqual([
      "Brady runs for\u2026",
      "Hathaway wins\u2026",
      "McIlroy wins\u2026",
    ]);
  });

  test("pickPreviewSubjects removes 24-char limit, prefers cuttable shorts per topic, and enforces max 1 sports topic", () => {
    const pack = makePack([
      makeSideCard("c1", "Odd stuff", "Bloomberg IPO"), // <3 words, skipped in favor of c4
      makeSideCard("c2", "Sports", "Longer sports headline than twenty four characters"),
      makeSideCard("c3", "Golf", "Rory wins Open"),
      makeSideCard("c4", "Odd stuff", "Brady runs for president"),
      makeSideCard("c5", "Stars", "Hathaway wins an Oscar"),
    ]);
    const picked = pickPreviewSubjects(pack.cards);
    expect(picked).toEqual({
      subjects: [
        "Brady runs for president",
        "Longer sports headline than twenty four characters",
        "Hathaway wins an Oscar",
      ],
      halfSentences: [
        "Brady runs for\u2026",
        "Longer sports\u2026",
        "Hathaway wins\u2026",
      ],
      remaining: 2,
    });
  });

  test("row 1: plain link or invalid/missing score prints three half-sentences + Guess the chance.", () => {
    const pack = makePack([
      makeSideCard("c1", "Odd stuff", "Brady runs for president"),
      makeSideCard("c2", "Stars", "Hathaway wins an Oscar"),
      makeSideCard("c3", "Sports", "McIlroy wins the Open"),
      ...Array.from({ length: 12 }, (_, i) => makeSideCard(`x${i}`, "Odd stuff", `Extra card item ${i}`)),
    ]);
    for (const rawScore of [undefined, "", "-1", "16.5", "999", "abc"]) {
      const meta = buildGuessShareMetadata({ pack, rawName: "Sam", rawScore });
      expect(meta.title).toBeUndefined();
      expect(meta.openGraph?.title).toBe(
        "Brady runs for\u2026 Hathaway wins\u2026 McIlroy wins\u2026 Guess the chance.",
      );
      expect(meta.twitter?.title).toBe(meta.openGraph?.title);
      expect(meta.openGraph?.description).toBe(PLAIN_GUESS_DESCRIPTION);
      expect(meta.twitter?.description).toBe(PLAIN_GUESS_DESCRIPTION);
    }
  });

  test("row 2: valid n and valid s prints challenger score title and Today description", () => {
    const pack = makeStandard15Pack();
    const meta = buildGuessShareMetadata({ pack, rawName: "  Sam  ", rawScore: "165" });
    expect(meta.title).toBeUndefined();
    expect(meta.openGraph?.title).toBe("Sam scored 165. Can you beat it?");
    expect(meta.twitter?.title).toBe("Sam scored 165. Can you beat it?");
    expect(meta.openGraph?.description).toBe(
      "Today: Brady runs for president, McIlroy wins the Open, Hathaway wins an Oscar and 12 more. Oddly Fun on Bain Luck. No betting.",
    );
    expect(meta.twitter?.description).toBe(meta.openGraph?.description);
    expect(meta.openGraph?.images).toEqual([
      { url: "/guess/share-image?s=165&n=Sam", width: 1200, height: 630, alt: GUESS_SHARE_ALT },
    ]);
    expect(meta.twitter?.images).toEqual(["/guess/share-image?s=165&n=Sam"]);
  });

  test("row 3: valid s with missing or control-only n uses Can you beat {s} today?", () => {
    const pack = makeStandard15Pack();
    for (const rawName of [undefined, "", "   ", "\x00\x1f"]) {
      const meta = buildGuessShareMetadata({ pack, rawName, rawScore: "165" });
      expect(meta.title).toBeUndefined();
      expect(meta.openGraph?.title).toBe("Can you beat 165 today?");
      expect(meta.twitter?.title).toBe("Can you beat 165 today?");
      expect(meta.openGraph?.description).toBe(
        "Today: Brady runs for president, McIlroy wins the Open, Hathaway wins an Oscar and 12 more. Oddly Fun on Bain Luck. No betting.",
      );
    }
  });

  test("row 4: failed or timed-out pack read falls back cleanly with zero errors", async () => {
    global.fetch = jest.fn().mockRejectedValue(new Error("timeout")) as unknown as typeof fetch;
    const pack = await fetchPackForMetadata("2024-06-14");
    expect(pack).toBeNull();

    const meta = await generateMetadata({
      searchParams: Promise.resolve({ n: "Sam", s: "165", day: "2024-06-14" }),
    });
    expect(meta.openGraph?.title).toBe(DEFAULT_GUESS_TITLE);
    expect(meta.twitter?.title).toBe(DEFAULT_GUESS_TITLE);
    expect(meta.openGraph?.description).toBe(PLAIN_GUESS_DESCRIPTION);
    expect(meta.twitter?.description).toBe(PLAIN_GUESS_DESCRIPTION);
  });

  test("forwards day query param, caches for 600s, and enforces score upper bound", async () => {
    const pack = makeStandard15Pack();
    expect(maxPackScore(pack)).toBe(200);
    expect(parseChallengeParams("Sam", "200", 200)).toEqual({ name: "Sam", score: 200 });
    expect(parseChallengeParams("Sam", "201", 200)).toEqual({ name: "Sam", score: null });

    const fetchMock = jest.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ pack }),
    });
    global.fetch = fetchMock as unknown as typeof fetch;

    const meta = await generateMetadata({
      searchParams: Promise.resolve({ day: "2024-06-14", n: "Sam", s: "165" }),
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, opts] = fetchMock.mock.calls[0];
    expect(String(url)).toContain("/api/guess/today?day=2024-06-14");
    expect(opts.next).toEqual({ revalidate: 600 });
    expect(meta.openGraph?.title).toBe("Sam scored 165. Can you beat it?");
  });

  test("guards: never prints percentages or venue names even if pack/name tries to smuggle one", () => {
    const dirtyPack = makePack([
      makeSideCard("c1", "Odd stuff", "Bad 75% claim"),
      makeSideCard("c2", "Odd stuff", "EU fines TikTok soon"),
      makeSideCard("c3", "Stars", "Hathaway wins an Oscar"),
      makeSideCard("c4", "Sports", "McIlroy wins the Open"),
      makeSideCard("c5", "Tech", "Kalshi market test"),
    ]);
    const meta = buildGuessShareMetadata({
      pack: dirtyPack,
      rawName: "Sam 50%",
      rawScore: "20",
    });
    const combined = [
      meta.openGraph?.title,
      meta.twitter?.title,
      meta.openGraph?.description,
      meta.twitter?.description,
    ].join(" ");
    expect(combined).not.toMatch(/\d+\s*%/);
    expect(combined).not.toMatch(/\b(kalshi|polymarket|sportsbook|betmgm|draftkings|fanduel)\b/i);
    expect(meta.openGraph?.title).toBe("Can you beat 20 today?");
  });

  test("7-day 105-card regression guard keeps and drops exact cards and produces expected daily titles", () => {
    const sevenDaySpecs: Array<{
      label: string;
      cards: [string, string][];
      expectedKept: string[];
      expectedDropped: string[];
      expectedTitle: string;
    }> = [
      {
        label: "2024-06-09",
        cards: [
          ["Sports", "Sharks make the playoffs"],
          ["Sports", "The 49ers in the NFC title game, or the Warriors in the playoffs"],
          ["Odd stuff", "iPhone 18 by February"],
          ["Odd stuff", "Roblox worth more than Epic"],
          ["Stars", "Project Hail Mary gets a nomination"],
          ["Sports", "Jeremiah Smith wins the Heisman"],
          ["Stars", "Dune: Part Three’s opening"],
          ["Odd stuff", "Chopsticks catch Starship"],
          ["Sports", "Premier League top scorer"],
          ["Stars", "Joe Henley wins The Voice"],
          ["Sports", "McIlroy wins the Masters"],
          ["Stars", "Mariah Carey gets a number one"],
          ["Odd stuff", "A recipe for gold is confirmed"],
          ["Sports", "Brady at the Super Bowl"],
          ["Sports", "Giants make the playoffs"],
        ],
        expectedKept: [
          "Sharks make\u2026",
          "Roblox worth\u2026",
          "Jeremiah Smith wins\u2026",
          "Chopsticks catch\u2026",
          "Joe Henley wins\u2026",
          "McIlroy wins\u2026",
          "Mariah Carey gets\u2026",
          "Giants make\u2026",
        ],
        expectedDropped: [
          "The 49ers in the NFC title game, or the Warriors in the playoffs",
          "iPhone 18 by February",
          "Project Hail Mary gets a nomination",
          "Dune: Part Three’s opening",
          "Premier League top scorer",
          "A recipe for gold is confirmed",
          "Brady at the Super Bowl",
        ],
        expectedTitle: "Sharks make\u2026 Roblox worth\u2026 Joe Henley wins\u2026 Guess the chance.",
      },
      {
        label: "2024-06-10",
        cards: [
          ["Stars", "Doomsday opens at $400 million"],
          ["Sports", "Ohtani at the Super Bowl, or a Sabres playoff win"],
          ["Odd stuff", "2026 the hottest year"],
          ["Stars", "An Oscar nod for Dune: Part Three, or one for Toy Story 5’s song"],
          ["Sports", "Celtics reach the Cup final"],
          ["Stars", "Nolan wins best director"],
          ["Stars", "Best animated movie"],
          ["Sports", "Harbaugh is Coach of the Year"],
          ["Odd stuff", "Grammy for video game music"],
          ["Odd stuff", "Under five Starship flights"],
          ["Sports", "Brady in a Super Bowl ad"],
          ["Stars", "Dandelion wins a Grammy"],
          ["Odd stuff", "Sindarov wins the chess crown"],
          ["Sports", "Haaland tops athlete searches"],
          ["Sports", "Messi retires"],
        ],
        expectedKept: [
          "Doomsday opens at\u2026",
          "Celtics reach\u2026",
          "Nolan wins\u2026",
          "Harbaugh is\u2026",
          "Dandelion wins\u2026",
          "Sindarov wins\u2026",
          "Haaland tops\u2026",
        ],
        expectedDropped: [
          "Ohtani at the Super Bowl, or a Sabres playoff win",
          "2026 the hottest year",
          "An Oscar nod for Dune: Part Three, or one for Toy Story 5’s song",
          "Best animated movie",
          "Grammy for video game music",
          "Under five Starship flights",
          "Brady in a Super Bowl ad",
          "Messi retires",
        ],
        expectedTitle: "Doomsday opens at\u2026 Celtics reach\u2026 Sindarov wins\u2026 Guess the chance.",
      },
      {
        label: "2024-06-11",
        cards: [
          ["Stars", "Taylor Swift is Spotify’s number three"],
          ["Sports", "Duke in the Final Four, or Luka as an MVP finalist"],
          ["Odd stuff", "Snow in Seattle on Christmas"],
          ["Stars", "A new Kendrick Lamar song, or a Mario movie search surge"],
          ["Odd stuff", "Google’s AI ends the year on top"],
          ["Odd stuff", "An all-AI series on Netflix"],
          ["Stars", "Whishaw is Q again"],
          ["Stars", "Doomsday above 70 with critics"],
          ["Sports", "The 2038 World Cup host"],
          ["Stars", "Best TV comedy"],
          ["Sports", "Celtics win the East"],
          ["Stars", "A new NewJeans song"],
          ["Odd stuff", "Roblox tops 135 million a day"],
          ["Sports", "Wembanyama is Finals MVP"],
          ["Stars", "Garfield wins an Oscar"],
        ],
        expectedKept: [
          "Taylor Swift is\u2026",
          "Whishaw is\u2026",
          "Celtics win\u2026",
          "Roblox tops\u2026",
          "Wembanyama is\u2026",
          "Garfield wins\u2026",
        ],
        expectedDropped: [
          "Duke in the Final Four, or Luka as an MVP finalist",
          "Snow in Seattle on Christmas",
          "A new Kendrick Lamar song, or a Mario movie search surge",
          "Google’s AI ends the year on top",
          "An all-AI series on Netflix",
          "Doomsday above 70 with critics",
          "The 2038 World Cup host",
          "Best TV comedy",
          "A new NewJeans song",
        ],
        expectedTitle: "Taylor Swift is\u2026 Celtics win\u2026 Roblox tops\u2026 Guess the chance.",
      },
      {
        label: "2024-06-12",
        cards: [
          ["Sports", "Caleb Williams an MVP finalist"],
          ["Stars", "Tom Holland on Kimmel, or a new Playboi Carti album"],
          ["Odd stuff", "The pope wins the Peace Prize"],
          ["Sports", "Caitlin Clark wins MVP, or stays with the Indiana Fever"],
          ["Stars", "Arknights: Endfield wins best mobile game"],
          ["Stars", "Cruise wins a Golden Globe"],
          ["Sports", "Florida in the title game"],
          ["Odd stuff", "Grynspan leads the United Nations"],
          ["Sports", "The MVP’s division"],
          ["Stars", "Best musical theater album"],
          ["Sports", "Yankees win the World Series"],
          ["Stars", "A new Megan Thee Stallion album"],
          ["Odd stuff", "Armenia in Eurovision’s top five"],
          ["Sports", "England wins the 2030 World Cup"],
          ["Stars", "Chalamet on The Tonight Show"],
        ],
        expectedKept: [
          "Caitlin Clark wins\u2026",
          "Cruise wins\u2026",
          "Grynspan leads\u2026",
          "Yankees win\u2026",
          "England wins\u2026",
        ],
        expectedDropped: [
          "Caleb Williams an MVP finalist",
          "Tom Holland on Kimmel, or a new Playboi Carti album",
          "The pope wins the Peace Prize",
          "Arknights: Endfield wins best mobile game",
          "Florida in the title game",
          "The MVP’s division",
          "Best musical theater album",
          "A new Megan Thee Stallion album",
          "Armenia in Eurovision’s top five",
          "Chalamet on The Tonight Show",
        ],
        expectedTitle: "Caitlin Clark wins\u2026 Cruise wins\u2026 Grynspan leads\u2026 Guess the chance.",
      },
      {
        label: "2024-06-13",
        cards: [
          ["Odd stuff", "Duolingo says “chess”"],
          ["Sports", "A Spurs NBA Cup, or 45,000 points for LeBron"],
          ["Sports", "A new women’s marathon record"],
          ["Stars", "A Kardashian engagement, or a Golden Globe nod for The Devil Wears Prada 2"],
          ["Sports", "Raya keeps the most clean sheets"],
          ["Sports", "The 2030 final in Madrid"],
          ["Stars", "Moore wins a Golden Globe"],
          ["Odd stuff", "47,400 McDonald’s restaurants"],
          ["Sports", "TIME’s Athlete of the Year"],
          ["Stars", "The next Bond film’s female lead"],
          ["Sports", "Bills win the Super Bowl"],
          ["Stars", "Madonna wins a Grammy"],
          ["Odd stuff", "The Times says “Wordle”"],
          ["Sports", "Boozer is Rookie of the Year"],
          ["Odd stuff", "The FTC sues YouTube"],
        ],
        expectedKept: [
          "Duolingo says\u2026",
          "Raya keeps\u2026",
          "Moore wins\u2026",
          "Bills win\u2026",
          "Madonna wins\u2026",
          "The Times says\u2026",
          "Boozer is\u2026",
          "The FTC sues\u2026",
        ],
        expectedDropped: [
          "A Spurs NBA Cup, or 45,000 points for LeBron",
          "A new women’s marathon record",
          "A Kardashian engagement, or a Golden Globe nod for The Devil Wears Prada 2",
          "The 2030 final in Madrid",
          "47,400 McDonald’s restaurants",
          "TIME’s Athlete of the Year",
          "The next Bond film’s female lead",
        ],
        expectedTitle: "Duolingo says\u2026 Raya keeps\u2026 Moore wins\u2026 Guess the chance.",
      },
      {
        label: "2024-06-14",
        cards: [
          ["Sports", "Brazil makes the 2030 World Cup"],
          ["Stars", "Toy Story 5’s song: the Oscar, or the Grammy"],
          ["Odd stuff", "Two inches of snow in Detroit"],
          ["Sports", "South Africa wins the Rugby World Cup, or the Phillies reach the World Series"],
          ["Stars", "A new Stranger Things season"],
          ["Sports", "CJ Carr a Heisman finalist"],
          ["Odd stuff", "The Rock Hall’s new wing"],
          ["Sports", "Ronaldo’s next club"],
          ["Stars", "Best TV drama"],
          ["Stars", "Best soundtrack album"],
          ["Sports", "Shai is West finals MVP"],
          ["Stars", "Olivia Rodrigo wins best pop album"],
          ["Odd stuff", "An astronaut is Person of the Year"],
          ["Stars", "Spider-Man gets an effects nomination"],
          ["Stars", "Doomsday scores 85 with audiences"],
        ],
        expectedKept: [
          "Brazil makes\u2026",
          "South Africa wins\u2026",
          "Shai is\u2026",
          "Olivia Rodrigo wins\u2026",
          "Spider-Man gets\u2026",
          "Doomsday scores\u2026",
        ],
        expectedDropped: [
          "Toy Story 5’s song: the Oscar, or the Grammy",
          "Two inches of snow in Detroit",
          "A new Stranger Things season",
          "CJ Carr a Heisman finalist",
          "The Rock Hall’s new wing",
          "Ronaldo’s next club",
          "Best TV drama",
          "Best soundtrack album",
          "An astronaut is Person of the Year",
        ],
        expectedTitle: "Brazil makes\u2026 Olivia Rodrigo wins\u2026 Spider-Man gets\u2026 Guess the chance.",
      },
      {
        label: "2024-06-15",
        cards: [
          ["Odd stuff", "Brady runs for president"],
          ["Stars", "The Odyssey: best picture from the critics, or a Grammy for its music"],
          ["Odd stuff", "No magnitude 8 this year"],
          ["Sports", "A Canadiens playoff win, or a young NFL MVP"],
          ["Stars", "Digger gets a best picture nomination"],
          ["Odd stuff", "Musk worth $900 billion"],
          ["Stars", "Hathaway wins an Oscar"],
          ["Stars", "Holland’s Spider-Man in Doomsday"],
          ["Odd stuff", "1,400 Musk posts in December"],
          ["Sports", "Top of the Champions League table"],
          ["Sports", "McIlroy wins the Open"],
          ["Stars", "Cardi B wins best rap album"],
          ["Odd stuff", "The EU fines TikTok"],
          ["Sports", "McGregor fights Holloway next"],
          ["Stars", "Six weeks at number one for Taylor"],
        ],
        expectedKept: [
          "Brady runs for\u2026",
          "Digger gets\u2026",
          "Musk worth\u2026",
          "Hathaway wins\u2026",
          "McIlroy wins\u2026",
          "Cardi B wins\u2026",
          "The EU fines\u2026",
          "McGregor fights\u2026",
        ],
        expectedDropped: [
          "The Odyssey: best picture from the critics, or a Grammy for its music",
          "No magnitude 8 this year",
          "A Canadiens playoff win, or a young NFL MVP",
          "Holland’s Spider-Man in Doomsday",
          "1,400 Musk posts in December",
          "Top of the Champions League table",
          "Six weeks at number one for Taylor",
        ],
        expectedTitle: "Brady runs for\u2026 Digger gets\u2026 McIlroy wins\u2026 Guess the chance.",
      },
    ];

    for (const daySpec of sevenDaySpecs) {
      const kept: string[] = [];
      const dropped: string[] = [];
      const packCards = daySpec.cards.map(([topic, short], idx) => {
        const cut = cutToHalfSentence(short);
        if (cut !== null) kept.push(cut);
        else dropped.push(short);
        return makeSideCard(`${daySpec.label}-${idx}`, topic, short);
      });
      expect(kept).toEqual(daySpec.expectedKept);
      expect(dropped).toEqual(daySpec.expectedDropped);
      const pack = makePack(packCards, daySpec.label);
      const meta = buildGuessShareMetadata({ pack });
      expect(meta.title).toBeUndefined();
      expect(meta.openGraph?.title).toBe(daySpec.expectedTitle);
      expect(meta.twitter?.title).toBe(daySpec.expectedTitle);
    }
  });

  test("distinctTopics Pass 1 caps sports halves at one when non-sports topics exist", () => {
    const cards = [
      makeSideCard("nba-1", "NBA", "Celtics win the East"),
      makeSideCard("nfl-1", "NFL", "Chiefs win the AFC"),
      makeSideCard("pol-1", "Politics", "Senate passes the bill"),
      makeSideCard("tech-1", "Tech", "OpenAI ships new model"),
    ];
    const picked = pickPreviewSubjects(cards);
    expect(picked).not.toBeNull();
    // At most 1 of the 3 halfSentences comes from NBA/NFL when Politics/Tech exist.
    const halves = picked?.halfSentences ?? [];
    expect(halves).toHaveLength(3);
    expect(halves.filter((h) => h.startsWith("Celtics") || h.startsWith("Chiefs"))).toHaveLength(1);
  });

  test("preserves c=invite on /guess/shared canonical metadata URL (#15210)", () => {
    const pack = makeStandard15Pack();
    const meta = buildGuessShareMetadata({
      pack,
      rawC: "invite",
      rawUtmSource: "share",
      rawUtmMedium: "web",
      rawUtmCampaign: "game",
      rawContentType: "game",
      rawItemId: "2024-06-15",
    });
    expect(meta.alternates?.canonical).toBe(
      "/guess?c=invite&utm_source=share&utm_medium=web&utm_campaign=game&content_type=game&item_id=2024-06-15",
    );
    expect(meta.openGraph?.url).toBe(
      "/guess?c=invite&utm_source=share&utm_medium=web&utm_campaign=game&content_type=game&item_id=2024-06-15",
    );
  });
});
