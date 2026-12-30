// Scratch, never merged: does "Next card" cover the percentage or the explanation? Invented cards.
const { chromium } = require("@playwright/test");
const fs = require("fs");
const OUT = process.argv[2];
const BASE = "http://localhost:3199";
fs.mkdirSync(OUT, { recursive: true });
const SHORT = "The ferry runs daily.";
const LONG = "The harbor ferry has kept its winter timetable every year since 1998, and the council votes on the next one in the spring. A new boat counts, a bus in its place does not, and storms are left out.";
const side = (id, context, prompt) => ({ id, kind: "side", flavor: "side", ours: false, topic: "Local", emoji: "⛴️", extras: ["🌊", "🔔"], prompt, short: "Ferry", context, answer: 60 });
const versus = (id, context) => ({ id, kind: "versus", flavor: "versus", ours: true, topic: "Local", emoji: "⛴️", prompt: "Which is more likely?", short: "Ferry or tram", context,
  options: [{ label: "The harbor ferry keeps its winter timetable this season", short: "Ferry", emoji: "⛴️", percent: 72 }, { label: "The hill tram opens its new stop before the summer", short: "Tram", emoji: "🚋", percent: 31 }] });
const cards = [];
const P = "The harbor ferry keeps its winter timetable through the end of 2027";
[side("a1", SHORT, P), side("a2", LONG, P), versus("a3", SHORT), versus("a4", LONG), side("a5", SHORT, P)].forEach((c) => cards.push(c));
for (let i = 6; i <= 15; i++) cards.push(side(`a${i}`, SHORT, P));
const packOf = (longFirst) => ({ id: "2026-12-30", code: "zz", asOf: "Dec 30, 2026", perRound: 5, steps: ["Easy", "Medium", "Hard"].map((name) => ({ name, how: "Tap" })), coinTaps: Array(15).fill(1), topics: ["Local"], cards: longFirst ? [cards[1], cards[0], ...cards.slice(2)] : cards });
const SIZES = [[360, 540], [375, 553], [375, 667], [375, 704], [390, 844]];
const read = () => {
  const s = document.querySelector('[data-testid="reveal"]');
  const b = document.querySelector('[data-testid="next-button-sticky"]');
  if (!s || !b) return null;
  const br = b.getBoundingClientRect();
  const parts = [...s.querySelectorAll('[data-testid="context"], [data-testid^="world-number"]'), ...[...s.querySelectorAll('[data-testid="choices"] span')].filter((e) => /^\d+% chance$/.test(e.textContent.trim()))];
  const covered = parts.filter((p) => { const r = p.getBoundingClientRect(); return r.bottom > br.top + 0.5 && r.top < br.bottom - 0.5; }).map((p) => p.dataset.testid || "row %");
  const n = document.querySelector('[data-testid="consent-banner"]');
  const notice = n ? Math.round(n.getBoundingClientRect().height) : 0;
  const floor = n ? n.getBoundingClientRect().top : innerHeight - 57;
  const v = s.querySelector('[data-testid="reveal-verdict"]'), h = document.querySelector("header"); const hb = h ? h.getBoundingClientRect().bottom : 0; const bd = document.querySelector('[data-testid="board"]'); const bb = bd ? bd.getBoundingClientRect() : null; const at = v ? v.getBoundingClientRect() : null; const over = at && bb && bb.top < at.bottom - 1 && bb.bottom > at.top + 1; const lid = over ? bb.bottom : hb; const pr = parts.map((p) => p.getBoundingClientRect()); const pg = (e) => e ? Math.round(e.getBoundingClientRect().top + scrollY) : "-"; const geo = [lid, floor, pg(v), Math.round(Math.min(...pr.map((r) => r.top)) + scrollY), Math.round(Math.max(...pr.map((r) => r.bottom)) + scrollY), pg(b)].join("/"); return { geo, y: Math.round(scrollY), verdict: v ? v.getBoundingClientRect().top >= lid - 1 : null, allRead: pr.every((r) => r.top >= lid - 1 && r.bottom <= floor + 1), covered, position: getComputedStyle(b).position, buttonSeen: br.top < floor - 20 && br.bottom > 57, notice, over: document.documentElement.scrollWidth > innerWidth };
};
(async () => {
  const browser = await chromium.launch();
  const rows = [];
  await Promise.all(SIZES.flatMap(([w, h]) => [false, true].map(async (longFirst) => {
    const ctx = await browser.newContext({ viewport: { width: w, height: h }, deviceScaleFactor: 2, isMobile: true, hasTouch: true });
    const page = await ctx.newPage();
    await page.route((u) => u.port !== "3199", (r) => {
      const u = r.request().url();
      if (u.includes("/api/guess/today")) return r.fulfill({ json: { day: "2026-12-30", today_day: "2026-12-30", is_today: true, edition_code: "zz", pack_version: "1", frozen_at: "2026-12-30T08:00:00Z", pack: packOf(longFirst) }, headers: { "access-control-allow-origin": "*" } });
      return r.fulfill({ status: 404, json: {}, headers: { "access-control-allow-origin": "*" } });
    });
    await page.goto(`${BASE}/guess?utm_source=meta&utm_medium=paid&utm_campaign=livecheck&utm_content=x`);
    const rotate = async () => {
      await page.setViewportSize({ width: 844, height: 390 }); await page.waitForTimeout(400);
      const seen = new Set(); let pin = "";
      const end = await page.evaluate(() => document.documentElement.scrollHeight - innerHeight);
      for (let y = 0; y <= end; y += 12) { await page.evaluate((v) => scrollTo(0, v), y); const r = await page.evaluate(read); pin = r.position; r.covered.forEach((c) => seen.add(c)); }
      await page.setViewportSize({ width: w, height: h }); await page.waitForTimeout(300); await page.evaluate(() => scrollTo(0, 0));
      return `turned=${[...seen].join("+") || "clear"}/${pin}`;
    };
    for (let i = 0; i < 4; i++) {
      await page.locator('[data-testid^="tap-"]').first().waitFor({ timeout: 20000 });
      if (i > 0) await page.evaluate(() => scrollTo(0, document.documentElement.scrollHeight));
      await page.evaluate(() => document.querySelector('[data-testid^="tap-"]').click());
      await page.locator('[data-testid="reveal"]').waitFor();
      if (i === 0) await page.locator('[data-testid="consent-banner"]').waitFor({ timeout: 8000 });
      await page.waitForTimeout(700);
      const landed = await page.evaluate(read);
      await page.evaluate(() => scrollTo(0, 0));
      await page.waitForTimeout(120);
      const top = await page.evaluate(read);
      await page.screenshot({ path: `${OUT}/${w}x${h}-${longFirst ? "L" : "S"}-card${i + 1}.png` });
      const sweep = new Set();
      const max = await page.evaluate(() => document.documentElement.scrollHeight - innerHeight);
      for (let y = 0; y <= max; y += 12) { await page.evaluate((v) => scrollTo(0, v), y); (await page.evaluate(read)).covered.forEach((c) => sweep.add(c)); }
      const reachable = await page.evaluate(() => { const b = document.querySelector('[data-testid="next-button"]').getBoundingClientRect(); const n = document.querySelector('[data-testid="consent-banner"]'); return b.bottom <= (n ? n.getBoundingClientRect().top : innerHeight - 57) + 1; });
      const turned = i === 1 || i === 3 ? await rotate() : "";
      let after = null;
      if (i === 3) {
        await page.getByRole("button", { name: "Decline" }).click();
        await page.waitForTimeout(400); await page.evaluate(() => scrollTo(0, 0)); await page.waitForTimeout(120);
        after = await page.evaluate(read);
        await page.screenshot({ path: `${OUT}/${w}x${h}-${longFirst ? "L" : "S"}-card${i + 1}-dismissed.png` });
      }
      rows.push({ size: `${w}x${h}`, set: longFirst ? "L" : "S", card: i + 1, kind: await page.locator('[data-testid="reveal"]').getAttribute("data-kind"), notice: top.notice, onArrival: `${landed.covered.join("+") || "clear"},next=${landed.buttonSeen},read=${landed.allRead},verdict=${landed.verdict},y=${landed.y},geo=${landed.geo}`, atTop: top.covered.join("+") || "clear", anyScroll: [...sweep].join("+") || "clear", pin: top.position, seenAtTop: top.buttonSeen, reachable, sideways: top.over, dismissed: turned + " " + (after ? `${after.covered.join("+") || "clear"} ${after.position} seen=${after.buttonSeen} ${await rotate()}` : "") });
      await page.evaluate(() => scrollTo(0, 0));
      await page.locator('[data-testid="next-button"]').click();
      await page.waitForTimeout(600);
    }
    await ctx.close();
  })));
  rows.sort((a, b) => (a.size + a.set + a.card).localeCompare(b.size + b.set + b.card));
  console.log("ROWS " + JSON.stringify(rows));
  fs.writeFileSync(`${OUT}/rows.json`, JSON.stringify(rows, null, 1));
  await browser.close();
})().catch((e) => { console.error(e); process.exit(1); });
