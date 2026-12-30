import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import SettledGames from "../SettledGames";

const render = (payload: unknown) => renderToStaticMarkup(<SettledGames payload={payload} />);
const base = { price_basis: "published_pregame_home_win", minimum_n: 50 };
const sample = { status: "reported", n: 50, avg_prob: 0.63, actual: 0.6 };

test("legacy, unrelated or malformed publications leave the existing page intact", () => {
  for (const payload of [{}, null, { by_horizon: { cells: { "30d+": sample } } },
    { blended_vs_sources: { ...base, sources: { shadow: sample } } }]) {
    expect(render(payload)).toBe("");
  }
});

test("ordered windows distinguish zero, thin, refused and missing", () => {
  const html = render({ by_horizon: { ...base, cells: {
    "<24h": { ...sample, status: "withheld_low_n" },
    "1–7d": { ...sample, n: 49, actual: 0.987 },
    "30d+": { ...sample, actual: 0 },
  } } });
  expect(html).toMatch(/30d\+[\s\S]*63\.0%[\s\S]*0\.0%[\s\S]*7–30d[\s\S]*Unavailable[\s\S]*1–7d[\s\S]*49[\s\S]*Withheld[\s\S]*&lt;24h/);
  expect(html.match(/Withheld/g)).toHaveLength(2);
  expect(html).not.toMatch(/98\.7%|60\.0%/);
});

test("use only paired scores, honor both floors and never color a rounded tie", () => {
  const row = { ...sample, n: 60, brier: { blend: 0.125, source: 0.25 } };
  const html = render({ blended_vs_sources: { ...base, minimum_n: 60, sources: {
    betting: row, espn: { ...row, n: 59 },
    kalshi: { ...row, brier: { blend: 0.55551, source: 0.55552 } },
    polymarket: { ...row, brier: { blend: null, source: 0.1234 } },
    stat_model: { ...row, brier: { blend: 0.3, source: 0 } },
  } } });
  expect(html).toContain("0.2500");
  expect(html).toMatch(/text-kit-accent">0\.1250/);
  expect(html).toMatch(/text-kit-accent">0\.0000/);
  expect(html).toContain("Withheld");
  expect(html).not.toMatch(/0\.1234|text-kit-accent">0\.5555/);
});

test("a failed publication replaces scores with a notice until readings return", () => {
  const valid = {
    by_horizon: { ...base, cells: { "1–7d": sample } },
    blended_vs_sources: { ...base, sources: { betting: { ...sample, brier: { blend: 0.162, source: 0.197 } } } },
  };
  const unavailable = { status: "unavailable" };
  const first = render(valid);
  expect(first.match(/<table/g)).toHaveLength(2);
  const failed = render({ by_horizon: unavailable, blended_vs_sources: unavailable });
  expect(failed.match(/temporarily unavailable/g)).toHaveLength(2);
  expect(failed).not.toMatch(/<table|63\.0%|0\.1620/);
  const partial = render({ ...valid, by_horizon: { ...valid.by_horizon, ...unavailable } });
  expect(partial).toContain("temporarily unavailable");
  expect(partial).not.toContain("63.0%");
  expect(partial).toContain("0.1620");
  expect(render(valid)).toBe(first);
});
