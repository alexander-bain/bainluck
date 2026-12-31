// Scratch, never merged: the ad's own question and its send row, with the notice up. Invented cards.
const { chromium } = require("@playwright/test");
const SHORT = "The ferry runs daily.";
const LONG = "The harbor ferry has kept its winter timetable every year since 1998, and the council votes on the next one in the spring. A new boat counts, a bus in its place does not, and storms are left out.";
const opener = (context) => ({ id: "o1", kind: "versus", flavor: "versus", ours: true, topic: "Local", emoji: "⛴️", prompt: "Which is more likely?", short: "Ferry or tram", context,
  options: [{ label: "The harbor ferry keeps its winter timetable this season", short: "Ferry", emoji: "⛴️", percent: 72 }, { label: "The hill tram opens its new stop before the summer", short: "Tram", emoji: "🚋", percent: 31 }] });
const side = (i) => ({ id: `a${i}`, kind: "side", flavor: "side", ours: false, topic: "Local", emoji: "⛴️", extras: ["🌊"], prompt: "The harbor ferry keeps its winter timetable", short: "Ferry", context: SHORT, answer: 60 });
const pack = { id: "2026-12-30", code: "zz", asOf: "Dec 30, 2026", perRound: 5, steps: ["Easy", "Medium", "Hard"].map((name) => ({ name, how: "Tap" })), coinTaps: Array(15).fill(1), topics: ["Local"], cards: Array.from({ length: 15 }, (_, i) => side(i + 1)) };
const read = () => {
  const play = document.querySelector('[data-testid="ad-opener-play"]'); const s = play.closest("section");
  const send = document.querySelector('[data-testid="send-row-button"]');
  const parts = [...s.querySelectorAll('[data-testid="context"], [data-testid="row-percent"], [data-testid^="world-number"]')];
  const covered = [];
  for (const b of [play, send].filter(Boolean)) { const br = b.getBoundingClientRect(); for (const p of parts) { const r = p.getBoundingClientRect(); if (r.bottom > br.top + 0.5 && r.top < br.bottom - 0.5 && r.right > br.left && r.left < br.right) covered.push(p.dataset.testid); } }
  const n = document.querySelector('[data-testid="consent-banner"]');
  const floor = n ? n.getBoundingClientRect().top : innerHeight - 57;
  return { covered, n: parts.length, send: Boolean(send), ends: play.getBoundingClientRect().bottom <= floor + 1, sendEnds: !send || send.getBoundingClientRect().bottom <= floor + 1, notice: Boolean(n), side: document.documentElement.scrollWidth > innerWidth };
};
(async () => {
  const browser = await chromium.launch(); const rows = [];
  const links = { paid1: "utm_source=meta&utm_medium=paid&utm_campaign=livecheck&utm_content=x&opener=boston", paid2: "utm_source=meta&utm_medium=paid&utm_campaign=livecheck&utm_content=x&opener=boston", paid3: "utm_source=meta&utm_medium=paid&utm_campaign=livecheck&utm_content=x&opener=boston", friend: "c=invite&opener=boston&ask=1&utm_source=share&utm_content=ask_rival" };
  for (const [w, h] of [[360, 540], [375, 553], [375, 667], [390, 844], [844, 390]]) await Promise.all(Object.entries(links).flatMap(([who, q]) => [SHORT, LONG].map(async (ctxText) => {
    const ctx = await browser.newContext({ viewport: { width: w, height: h }, isMobile: true, hasTouch: true });
    const page = await ctx.newPage(); const row = { size: `${w}x${h}`, who, long: ctxText === LONG };
    try {
      await page.route((u) => u.port !== "3199", (r) => {
        const u = r.request().url(); const headers = { "access-control-allow-origin": "*" };
        if (u.includes("/api/guess/openers/")) return r.fulfill({ json: { card: opener(ctxText) }, headers });
        if (u.includes("/api/guess/today")) return r.fulfill({ json: { day: pack.id, today_day: pack.id, is_today: true, edition_code: "zz", pack_version: "1", frozen_at: "2026-12-30T08:00:00Z", pack }, headers });
        return r.fulfill({ status: 404, json: {}, headers });
      });
      await page.goto(`http://localhost:3199/guess?${q}`);
      await page.locator('[data-testid="ad-opener"] section button').first().click({ timeout: 20000 });
      await page.locator('[data-testid="ad-opener-play"]').waitFor({ timeout: 6000 }).catch(async () => { row.stuckOn = await page.evaluate(() => document.querySelector("main")?.innerText.replace(/\s+/g, " ").slice(0, 200)); await page.locator('[data-testid="ad-opener"] section button').first().click({ timeout: 3000 }); await page.locator('[data-testid="ad-opener-play"]').waitFor({ timeout: 6000 }); });
      await page.locator('[data-testid="consent-banner"]').waitFor({ timeout: 2500 }).catch(() => {});
      row.first = await page.evaluate(() => { const lid = document.querySelector("header")?.getBoundingClientRect().bottom ?? 0; const floor = innerHeight; const hid = ["ad-opener-verdict", "friend-compare"].filter((id) => { const e = document.querySelector(`[data-testid="${id}"]`); if (!e) return false; const r = e.getBoundingClientRect(); return r.top < lid - 1 || r.bottom > floor; }); return (hid.join("+") || "clear") + "@" + Math.round(scrollY); });
      // The site holds its notice back on this screen, so stand one in at the size measured on card 1.
      row.standIn = await page.evaluate(() => {
        if (document.querySelector('[data-testid="consent-banner"]')) return false;
        const d = document.createElement("div"); d.dataset.testid = "consent-banner";
        d.style.cssText = "position:fixed;left:0;right:0;bottom:57px;height:83px;background:#eee;z-index:60";
        document.body.appendChild(d); document.documentElement.style.setProperty("--consent-banner-height", "83px"); return true;
      });
      await page.waitForTimeout(600);
      const sweep = async () => { const seen = new Set(); let last; const max = await page.evaluate(() => document.documentElement.scrollHeight - innerHeight); for (let y = 0; y <= max + 11; y += 12) { await page.evaluate((v) => scrollTo(0, v), y); last = await page.evaluate(read); last.covered.forEach((c) => seen.add(c)); } return { covered: [...seen].join("+") || "clear", ...last, coveredList: undefined }; };
      const up = await sweep(); Object.assign(row, { send: up.send, notice: up.notice, parts: up.n, reach: up.ends && up.sendEnds, sideways: up.side });
      row.withNotice = await page.evaluate(() => 0) || (up.covered.length ? up.covered : "clear");
      const seen = new Set(); const max = await page.evaluate(() => document.documentElement.scrollHeight - innerHeight);
      for (let y = 0; y <= max; y += 12) { await page.evaluate((v) => scrollTo(0, v), y); (await page.evaluate(read)).covered.forEach((c) => seen.add(c)); }
      row.withNotice = [...seen].join("+") || "clear";
      await page.setViewportSize({ width: 844, height: 390 }); await page.waitForTimeout(300); const t = new Set(); const m2 = await page.evaluate(() => document.documentElement.scrollHeight - innerHeight);
      for (let y = 0; y <= m2; y += 12) { await page.evaluate((v) => scrollTo(0, v), y); (await page.evaluate(read)).covered.forEach((c) => t.add(c)); }
      row.turned = [...t].join("+") || "clear"; await page.setViewportSize({ width: w, height: h }); await page.waitForTimeout(300);
      await page.locator('[data-testid="ad-opener-play"]').click({ timeout: 5000 }); await page.locator('[data-testid^="tap-"]').first().waitFor({ timeout: 8000 }); row.next = true;
    } catch (e) { row.error = String(e.message).slice(0, 160).replace(/\n/g, " "); }
    rows.push(row); await ctx.close();
  })));
  for (const s of [...new Set(rows.map((r) => r.size))]) console.log(`::notice title=opener ${s}::` + rows.filter((r) => r.size === s).map((r) => JSON.stringify(r)).join(" ; "));
  await browser.close();
})();
