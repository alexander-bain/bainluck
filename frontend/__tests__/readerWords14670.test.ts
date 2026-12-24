/**
 * #14670 — A READER OF THE WEBSITE NEVER MEETS A WORD THE OWNER HAS RULED OUT.
 *
 * Reads the words written in `app/`, `components/`, `lib/` and `hooks/` (strings, templates
 * and the text between tags), leaves out what no reader sees (imports, types, keys, class
 * names, ids, analytics calls, comparisons), and fails on a ruled-out word that is not on
 * `ALLOWED`, or on a clock time that does not name its zone.
 *
 * TO ALLOW A SENTENCE: add its words to `ALLOWED` with the reason. An entry that matches
 * nothing fails too, so the list only shrinks.
 *
 * What it does not read: titles that come from a venue or the server (#14642 and
 * `backend/tests/test_server_*_guard_14671.py` hold those).
 */
import fs from "fs";
import path from "path";
import ts from "typescript";

import { atLeastLine } from "@/lib/atLeastLine";
import { zoneOnLastTick } from "@/lib/chartTimeline";
import { clauseAround, isSourceAttribution } from "@/lib/copyBans";
import { readerStamp, readerZoneName, withReaderZone } from "@/lib/readerClock";

const ROOT = path.join(__dirname, "..");

/** Not a reader's page, or a list of the banned words themselves. */
const NOT_READ = [
  /(^|\/)__tests__\//,
  /\.test\.tsx?$/,
  /^(app|components)\/admin\//,
  // Graders' and helpers' tools, and a showcase nothing links to.
  /^components\/grade\//,
  /^app\/kernels-preview\//,
  /^lib\/(ranking\/|labelPassSession|cuLabeling)/,
  /^lib\/(copyBans|evals\/copyRules)\.ts$/,
];

interface Rule {
  id: string;
  pattern: RegExp;
  say: string;
}

const RULES: Rule[] = [
  { id: "bet", pattern: /\b(bets?|betting|bettors?)\b|\block(ed)? (your )?picks?\b|\bpicks? (is|are) locked\b/i, say: '"sportsbooks" for the source, "guess" in a game, "No betting." for the promise' },
  { id: "blend", pattern: /\bblend(s|ed|ing)?\b/i, say: '"combined probability"' },
  { id: "price", pattern: /\b(un|re-)?pric(e|es|ed|ing)\b/i, say: '"probability" or "chance"' },
  { id: "checked", pattern: /\b(last )?checked (on|at|just now|\d|\$\{)|\blast checked\b/i, say: '"As of …" or "Updated …" for a number\'s age, "No recent probability" where there is none' },
  { id: "cohort", pattern: /\bcohorts?\b/i, say: '"group"' },
  { id: "edge", pattern: /\bedges?\b/i, say: "another word: this one is a betting word" },
  { id: "sharp", pattern: /\bsharp(s|er|est|ly)?\b/i, say: "another word: this one is a betting word" },
  { id: "curated", pattern: /\bcurat(e|es|ed|ing|ion)\b/i, say: '"picked" or "chosen"' },
  { id: "over-under", pattern: /\bo\/u\b|\bover\s*[/-]\s*unders?\b/i, say: '"at least N" (`lib/atLeastLine.ts`)' },
  { id: "question", pattern: /\bquestions?\b/i, say: '"card" in a game, "market" for a market ("Question 1 of 5" stays: 148: A)' },
  { id: "venue", pattern: /\b(Kalshi|Polymarket)\b/, say: "the market, not the venue's name; a source label may name it" },
  { id: "clock", pattern: /\d (AM|PM)\b(?! (PT|UTC)\b)|^[AP]M$/, say: "the time and its zone (`withReaderZone` in `lib/readerClock.ts`)" },
];

/** The promise itself, and two sportsbooks' names. Taken out before the words are read. */
const ALWAYS_FINE = [
  /\bNo betting\b/g,
  /\bProbability, not betting\b/gi,
  /\bnothing to bet, nothing to buy\b/gi,
  /\b(ESPN BET|Bally Bet)\b/g,
  // The owner's own sentence (579).
  /\bone clean number, thoughtfully blended from\b/gi,
];

const KEPT = "the owner kept this wording (148: A, #12538)";
const GOODS = "the price of goods in the world, which is what the market is about (ruling 138)";
const FOUNDER = "the owner's founder story; readers get it only if the older About page is switched back on";
const BY_SOURCE = "this paragraph is about how the two sources differ (Atlas's Keep rows on #14670)";
const TRADES = "the venue's own trades; no replacement ruled yet (#14670, the 'Not yet' table)";
const HOURS = "hour marks of one Pacific day, still without a zone";
const PHONE = "one list with the iPhone's, word for word; both change in #14669's pull request";

/**
 * `words` as they read, in one line. `elsewhere`: another open pull request held the line
 * when this landed (Dec 23), so it may not be here. Delete the word, or the entry, after.
 * `whole`: these words and no more, so a longer sentence that holds them still fails.
 */
const ALLOWED: { file: string; words: string; why: string; elsewhere?: true; whole?: true }[] = [
  { file: "app/guess/ChanceGame.tsx", words: "bet", why: "\"can you bet on anything here?\", which the game answers with no" },
  { file: "components/event/SharedEventLanding1D.tsx", words: "One clean number, blended from algorithms, prediction markets and sportsbooks.", why: "the owner's sentence, cut to one line (Call 394)" },
  { file: "lib/story-content.ts", words: "The same knowledge as a betting app.", why: FOUNDER },
  { file: "lib/story-content.ts", words: "what the sharpest prices imply", why: FOUNDER },
  { file: "lib/story-content.ts", words: "than a betting slip.", why: FOUNDER },
  { file: "app/economics/page.tsx", words: "Inflation & Consumer Prices", why: GOODS },
  { file: "app/economics/page.tsx", words: "Gas, oil, and the price at the pump", why: GOODS },
  { file: "app/economics/page.tsx", words: "Gas price", why: GOODS },
  { file: "app/economics/page.tsx", words: "Metal price", why: GOODS },
  { file: "app/economics/page.tsx", words: "Rates, prices, and the American dream", why: GOODS },
  { file: "components/economics/EconomicsAtlasView.tsx", words: "INFLATION & CONSUMER PRICES", why: GOODS },
  { file: "components/economics/EconomicsAtlasView.tsx", words: "Gas, oil, and the price at the pump", why: GOODS },
  { file: "components/economics/EconomicsAtlasView.tsx", words: "Gas price", why: GOODS },
  { file: "components/economics/EconomicsAtlasView.tsx", words: "Metal price", why: GOODS },
  { file: "app/economics/page.tsx", words: "The big macro question", why: KEPT, whole: true },
  { file: "app/daily/page.tsx", words: "Question", why: KEPT, whole: true }, // "Question {index + 1} of {total}"
  { file: "app/discover/page.tsx", words: "Question ${…} of ${…}", why: KEPT, whole: true },
  { file: "app/challenge/[id]/page.tsx", words: "Question 1 of 1", why: KEPT, whole: true },
  { file: "app/politics/page.tsx", words: "translates prediction-market prices into probabilities", why: TRADES },
  { file: "lib/archiveHistory.ts", words: "trade and quoted prices", why: TRADES },
  { file: "lib/archiveHistory.ts", words: "quoted prices (no trades)", why: TRADES },
  { file: "lib/archiveHistory.ts", words: "trade prices", why: TRADES },
  { file: "lib/propDivergence.ts", words: "no over/under line", why: "why a prop is left out, not a title; no replacement ruled yet (#14670)" },
  { file: "app/factory/CrewCard.tsx", words: "AM", why: 'the row of hours ends in "PT"' },
  { file: "app/factory/CrewCard.tsx", words: "PM", why: 'the row of hours ends in "PT"' },
  { file: "lib/discover/deadlineFamilyCard.ts", words: "AM", why: "goes through the helper two lines below" },
  { file: "lib/discover/deadlineFamilyCard.ts", words: "PM", why: "goes through the helper two lines below" },
  { file: "lib/discover/nflPlayoffsLookSheet.ts", words: "11:39 AM addition", why: "a note on a design sheet, for graders" },
  { file: "app/guess/BackTomorrowChecklist.tsx", words: "A reminder at 9:00 AM", why: "9:00 on the reader's own phone, in any zone" },
  { file: "app/about/page.tsx", words: "Questions or bugs?", why: "a reader's own question" },
  { file: "app/calibration/page.tsx", words: "Fair question — what about", why: "an ordinary question, asked and answered" },
  { file: "lib/liquidity.ts", words: "one we have not been able to question", why: "the verb" },
  { file: "lib/calibrationCorrections.ts", words: "Golf: prices that put two players in one event", why: PHONE, elsewhere: true },
  { file: "lib/calibrationCorrections.ts", words: "Soccer: older win-or-lose prices left the draw out", why: PHONE, elsewhere: true },
  { file: "lib/evals/freshness.ts", words: "Kalshi NBA coverage", why: "a label that names a source" },
  { file: "lib/evals/programRows.ts", words: "upcoming Polymarket", why: "a label that names a source", elsewhere: true },
  { file: "app/grade/game-nuggets/page.tsx", words: "Grade each nugget on one question", why: "a real question, printed right after it", elsewhere: true },
  { file: "components/evals/Watchers.tsx", words: "12 AM", why: HOURS, elsewhere: true },
  { file: "components/evals/Watchers.tsx", words: "6 AM", why: HOURS, elsewhere: true },
  { file: "components/evals/Watchers.tsx", words: "12 PM", why: HOURS, elsewhere: true },
  { file: "components/evals/Watchers.tsx", words: "6 PM", why: HOURS, elsewhere: true },
  { file: "app/calibration/page.tsx", words: "excluded — completely on Kalshi, and on Polymarket only near its 50%", why: BY_SOURCE },
  { file: "app/calibration/page.tsx", words: "Kalshi leaves out", why: BY_SOURCE },
  { file: "app/calibration/page.tsx", words: "outcome that never traded. Polymarket leaves out only", why: BY_SOURCE },
  { file: "app/calibration/page.tsx", words: "never-traded Polymarket outcomes are left out this way", why: BY_SOURCE },
];

/**
 * Places that write an hour and name its zone somewhere other than the same call. The count
 * is exact: one more bare clock in the file fails.
 */
const ZONE_NAMED_BESIDE: Record<string, { clocks: number; how: string }> = {
  "lib/readerClock.ts": { clocks: 0, how: "the helper" },
  "components/atlas/atlasStateCopy.ts": { clocks: 2, how: 'one adds "PT", one goes through the helper on the next line' },
  "lib/asOfStamp.ts": { clocks: 1, how: "goes through the helper two lines below" },
  "lib/liquidity.ts": { clocks: 1, how: "goes through the helper on the next line" },
  "lib/publicationJourney.ts": { clocks: 1, how: 'adds "PT"' },
  "lib/guess/rodeoServed.ts": { clocks: 0, how: 'adds "PT"' },
  "lib/searchEval.ts": { clocks: 1, how: 'adds "PT"' },
  "lib/collectionShareRows.ts": { clocks: 1, how: 'adds "PT" (the file comes with #16488)' },
  "lib/evals/truth.ts": { clocks: 1, how: 'adds "PT"' },
  "lib/evals/watchers.ts": { clocks: 1, how: "reads the Pacific hour as a number; nothing is printed" },
  "lib/guess/engine.ts": { clocks: 1, how: "reads the Pacific hour as a number; nothing is printed" },
  "lib/discover/deadlineFamilyCard.ts": { clocks: 1, how: "reads the hour as a number; nothing is printed" },
  "lib/chartAxisTimeLabel.ts": { clocks: 3, how: "axis labels; `formatLastAxisTime` names the row's zone" },
  "lib/contenderChart.ts": { clocks: 2, how: "axis labels; `nameZoneOnNewest` names the row's zone" },
  "components/DisagreementChart.tsx": { clocks: 1, how: "axis labels; the last names the row's zone" },
  "lib/event/liveUpdateStream.ts": { clocks: 1, how: "built from parts, then named" },
  "components/event/FinalForecastDetails.tsx": { clocks: 2, how: "a range: its end names the zone" },
  "components/event/ProjectedFinalPointsChart.tsx": { clocks: 1, how: "axis labels; the last names the row's zone" },
  "components/GamePlayCard.tsx": { clocks: 2, how: "compared bare, named where they are printed" },
};

interface Copy {
  file: string;
  line: number;
  text: string;
}

function sourceFiles(): string[] {
  const out: string[] = [];
  const walk = (dir: string) => {
    for (const entry of fs.readdirSync(path.join(ROOT, dir), { withFileTypes: true })) {
      const rel = `${dir}/${entry.name}`;
      if (entry.isDirectory()) walk(rel);
      else if (/\.tsx?$/.test(entry.name) && !NOT_READ.some((skip) => skip.test(rel))) out.push(rel);
    }
  };
  ["app", "components", "lib", "hooks"].forEach(walk);
  return out;
}

const parse = (file: string, source: string) =>
  ts.createSourceFile(file, source, ts.ScriptTarget.Latest, true, file.endsWith("x") ? ts.ScriptKind.TSX : ts.ScriptKind.TS);

/** Attributes and keys whose value is code, never words on the page. */
const CODE_ATTRIBUTE =
  /^(className|style|href|src|id|key|type|name|role|rel|target|method|action|htmlFor|as|variant|size|tone|d|viewBox|fill|stroke|transform|points|sizes|loading|testId|on[A-Z].*|data-.*)$/;
const CODE_KEY = /^(why|why_it_exists|rationale|id|key|kind|type|source|slug|href|className|testId|event_name)$/;
const CODE_CALL =
  /(^|\.)(log|warn|error|info|debug|require|track\w*|captureException|captureMessage|startsWith|endsWith|includes|indexOf|split|join|has|get|set|getItem|setItem|removeItem|delete|append|querySelector|querySelectorAll|getElementById|addEventListener|removeEventListener|localeCompare|test|match|cn|clsx|fetch\w*|apiFetch)$/;
const CODE_NEW = /^(RegExp|Error|TypeError|URL|URLSearchParams|CustomEvent|Event|EventSource)$/;
const COMPARES = new Set([
  ts.SyntaxKind.EqualsEqualsEqualsToken,
  ts.SyntaxKind.ExclamationEqualsEqualsToken,
  ts.SyntaxKind.EqualsEqualsToken,
  ts.SyntaxKind.ExclamationEqualsToken,
  ts.SyntaxKind.InKeyword,
]);

/** True when this string is an identifier, a class name or a machine's word. */
function isCode(node: ts.Node): boolean {
  let child: ts.Node = node;
  for (let at = node.parent; at; child = at, at = at.parent) {
    if (ts.isImportDeclaration(at) || ts.isExportDeclaration(at) || ts.isTypeNode(at)) return true;
    if (ts.isTypeAliasDeclaration(at) || ts.isInterfaceDeclaration(at) || ts.isThrowStatement(at)) return true;
    if (ts.isPropertyAssignment(at) && (at.name === child || CODE_KEY.test(at.name.getText()))) return true;
    if (ts.isElementAccessExpression(at) && at.argumentExpression === child) return true;
    if (ts.isCaseClause(at) && at.expression === child) return true;
    if (ts.isBinaryExpression(at) && COMPARES.has(at.operatorToken.kind)) return true;
    if (ts.isJsxAttribute(at)) return CODE_ATTRIBUTE.test(at.name.getText());
    if (ts.isCallExpression(at) && child !== at.expression && CODE_CALL.test(at.expression.getText())) return true;
    if (ts.isNewExpression(at) && child !== at.expression && CODE_NEW.test(at.expression.getText())) return true;
    if (ts.isFunctionLike(at)) return false;
  }
  return false;
}

const ENTITY: Record<string, string> = { mdash: "—", ndash: "–", rsquo: "’", lsquo: "‘", ldquo: "“", rdquo: "”", amp: "&", apos: "'", quot: '"', nbsp: " ", middot: "·" };
const asRead = (text: string) =>
  text.replace(/&(\w+);/g, (all, name: string) => ENTITY[name] ?? all).replace(/\s+/g, " ").trim();

/** Every run of words this file can put in front of a reader. */
function readerCopy(file: string, source: string): Copy[] {
  const tree = parse(file, source);
  const out: Copy[] = [];
  const add = (node: ts.Node, text: string) => {
    const words = asRead(text);
    // One lower-case word is an id ("price"), not copy, and nothing here can tell them apart.
    if (!words || (/^[a-z0-9_:./#@$%&=?+*,-]+$/.test(words) && !ts.isJsxText(node))) return;
    out.push({ file, line: tree.getLineAndCharacterOfPosition(node.getStart()).line + 1, text: words });
  };
  const visit = (node: ts.Node) => {
    if (ts.isJsxText(node)) add(node, node.text);
    else if ((ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node)) && !isCode(node)) add(node, node.text);
    else if (ts.isTemplateExpression(node) && !isCode(node)) {
      add(node, node.head.text + node.templateSpans.map((span) => `\${…}${span.literal.text}`).join(""));
    }
    ts.forEachChild(node, visit);
  };
  visit(tree);
  return out;
}

/** The rules a run of words breaks, once the promise and the source credits are set aside. */
function broken(text: string): Rule[] {
  const words = ALWAYS_FINE.reduce((left, fine) => left.replace(fine, " "), text);
  return RULES.filter((rule) => {
    if (rule.id !== "venue") return rule.pattern.test(words);
    // "(Kalshi)" at the end of a label is a credit, as "Kalshi · 10 cities" is.
    const prose = words.replace(/\((Kalshi|Polymarket)\)\.?$/, "");
    const at = prose.search(rule.pattern);
    return at >= 0 && !isSourceAttribution(clauseAround(prose, at));
  });
}

/** A file worth parsing. `"AM"` on its own is how a clock is put together by hand. */
const WORTH_READING = new RegExp([...RULES.map((rule) => rule.pattern.source), '"[AP]M"'].join("|"), "i");
const HOUR = /\b(hour|timeStyle)\b|h{1,2}:mm/;

/** Calls that write an hour, and whether each sits inside a call that names its zone. */
function bareClocks(file: string, source: string): number[] {
  const tree = parse(file, source);
  const withHour = new Set<string>();
  const lines: number[] = [];
  const names = (node: ts.CallExpression | ts.NewExpression) => {
    const callee = node.expression.getText();
    const args = (node.arguments ?? []).map((arg) => arg.getText()).join(", ");
    if (/\.toLocaleTimeString$/.test(callee)) return !/timeZoneName/.test(args);
    if (/(\.toLocale(Date)?String|\bDateTimeFormat|^format|^fmtDate)$/.test(callee)) {
      return (HOUR.test(args) || Array.from(withHour).some((name) => new RegExp(`\\b${name}\\b`).test(args))) && !/timeZoneName/.test(args);
    }
    return false;
  };
  const visit = (node: ts.Node) => {
    if (ts.isVariableDeclaration(node) && node.initializer && ts.isObjectLiteralExpression(node.initializer) && /\bhour:/.test(node.initializer.getText())) {
      withHour.add(node.name.getText());
    }
    if ((ts.isCallExpression(node) || ts.isNewExpression(node)) && names(node)) {
      let named = false;
      for (let at: ts.Node | undefined = node.parent; at && !ts.isFunctionLike(at); at = at.parent) {
        if (ts.isCallExpression(at) && at.expression.getText() === "withReaderZone") named = true;
      }
      if (!named) lines.push(tree.getLineAndCharacterOfPosition(node.getStart()).line + 1);
    }
    ts.forEachChild(node, visit);
  };
  visit(tree);
  return lines;
}

const files = sourceFiles().map((file) => ({ file, source: fs.readFileSync(path.join(ROOT, file), "utf8") }));

describe("#14670 — ruled-out words", () => {
  const hits = files
    .filter(({ source }) => WORTH_READING.test(source))
    .flatMap(({ file, source }) => readerCopy(file, source))
    .flatMap((copy) => broken(copy.text).map((rule) => ({ ...copy, rule })));
  const allowed = (hit: { file: string; text: string }) =>
    ALLOWED.find(
      (entry) => entry.file === hit.file && (entry.whole ? hit.text === entry.words : hit.text.includes(entry.words)),
    );

  it("no page, card or label prints one", () => {
    const report = hits
      .filter((hit) => !allowed(hit))
      .map((hit) => `${hit.file}:${hit.line} [${hit.rule.id}] ${hit.text.slice(0, 140)}\n    say: ${hit.rule.say}`);
    expect(report).toEqual([]);
  });

  it("every allowed sentence is still on the site", () => {
    const used = new Set(hits.map(allowed));
    const gone = ALLOWED.filter((entry) => !entry.elsewhere && !used.has(entry));
    expect(gone.map((entry) => `${entry.file}: ${entry.words}`)).toEqual([]);
  });

  it("keeps the owner's two wordings (148: A) as they stand, and no other question on those pages", () => {
    const kept = (file: string, source: string) =>
      readerCopy(file, source).filter((copy) => broken(copy.text).length > 0).map((copy) => allowed(copy)?.why);
    expect(kept("app/economics/page.tsx", 'const a = <Section title="The big macro question" />;')).toEqual([KEPT]);
    expect(kept("app/daily/page.tsx", "const a = <p>Question {index + 1} of {total}</p>;")).toEqual([KEPT]);
    expect(kept("app/discover/page.tsx", "const a = `Question ${at} of ${goal}`;")).toEqual([KEPT]);
    expect(kept("app/challenge/[id]/page.tsx", "const a = <span>Question 1 of 1</span>;")).toEqual([KEPT]);
    expect(kept("app/daily/page.tsx", "const a = <p>Questions are on their way</p>;")).toEqual([undefined]);
    expect(kept("app/discover/page.tsx", 'const a = "Next question";')).toEqual([undefined]);
    expect(kept("app/economics/page.tsx", "const a = <p>The big macro question, answered</p>;")).toEqual([undefined]);
    expect(kept("app/play/page.tsx", "const a = <span>Question 1 of 1</span>;")).toEqual([undefined]);
  });

  it("catches each word where a reader would meet it, and not where only code does", () => {
    const seen = (source: string) =>
      readerCopy("x.tsx", source).flatMap((copy) => broken(copy.text)).map((rule) => rule.id);
    expect(seen("const a = <p>No price yet</p>;")).toEqual(["price"]);
    expect(seen("const a = <p title={`Last checked ${age}`}>62%</p>;")).toEqual(["checked"]);
    expect(seen('setMessage("Could not lock your pick. Your pick is locked");')).toEqual(["bet"]);
    expect(seen("const label = `${player} O/U ${line}`;")).toEqual(["over-under"]);
    expect(seen('const note = "Read from Kalshi and Polymarket each hour.";')).toEqual(["venue"]);
    expect(seen('const a = { title: "Bain Luck blend", dek: "Next question" };')).toEqual(["blend", "question"]);
    // Code, a source credit, and the promise.
    expect(seen('const a = <p className="price edge" data-price-state="dark">Kalshi 62%</p>;')).toEqual([]);
    expect(seen('import x from "@/lib/blend"; type T = "price question"; track("price cohort");')).toEqual([]);
    expect(seen("const a = <p>Probability, not betting. Nothing to bet, nothing to buy.</p>;")).toEqual([]);
    expect(seen('const a = "Liquidity filter (Kalshi)";')).toEqual([]);
  });
});

describe("#14670 — a clock time names its zone", () => {
  it("no page writes an hour without one", () => {
    const report = files
      // The Factory prints "PT" beside every time it writes, in the JSX.
      .filter(({ file, source }) => !file.startsWith("app/factory/") && (HOUR.test(source) || /toLocaleTimeString/.test(source)))
      .flatMap(({ file, source }) => {
        const lines = bareClocks(file, source);
        const known = ZONE_NAMED_BESIDE[file]?.clocks ?? 0;
        return lines.length === known ? [] : [`${file}: ${lines.length} bare, ${known} expected (lines ${lines.join(", ")}). Wrap it in withReaderZone().`];
      });
    expect(report).toEqual([]);
  });

  it("says PT to a Pacific reader and the zone's own short name to everyone else", () => {
    const winter = new Date("2020-02-03T20:10:00Z");
    const summer = new Date("2020-07-01T20:10:00Z");
    expect(readerZoneName(winter, "America/Los_Angeles")).toBe("PT");
    expect(readerZoneName(summer, "America/Los_Angeles")).toBe("PT");
    expect(readerZoneName(winter, "America/New_York")).toBe("EST");
    expect(readerZoneName(summer, "America/New_York")).toBe("EDT");
    expect(readerStamp(winter, "America/Los_Angeles")).toMatch(/^\w+ 3, 12:10 PM PT$/);
    expect(readerStamp(winter, "America/New_York")).toMatch(/^\w+ 3, 3:10 PM EST$/);
    // The suite runs in UTC, so this is a UTC reader's own clock.
    expect(withReaderZone("Today 8:10 PM", winter)).toBe("Today 8:10 PM UTC");
    // No time to date: no zone, and never "Invalid Date PT".
    expect(withReaderZone("", winter)).toBe("");
    expect(withReaderZone("TBD", new Date("not a date"))).toBe("TBD");
  });

  it("a row of chart times names it once, on the last label", () => {
    const data = ["19:05", "20:00", "22:05"].map((t) => ({ timestamp: `2020-02-03T${t}:00Z`, time: t }));
    const label = zoneOnLastTick(data, ["19:05", "20:00", "22:05"]);
    expect(["19:05", "20:00", "22:05"].map(label)).toEqual(["19:05", "20:00", "22:05 UTC"]);
    expect(zoneOnLastTick([])("7:05 PM")).toBe("7:05 PM");
  });
});

describe("#14670 — a line in plain words", () => {
  it('a half-number line is "at least" the next whole number; a whole one stays "more than"', () => {
    expect(atLeastLine(24.5, "points", "point")).toBe("at least 25 points");
    expect(atLeastLine(0.5, "goals", "goal")).toBe("at least 1 goal");
    expect(atLeastLine(0.5)).toBe("at least 1");
    expect(atLeastLine(3, "runs", "run")).toBe("more than 3 runs");
  });
});
