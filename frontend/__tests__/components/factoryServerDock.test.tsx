import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import ServerDock from "@/app/factory/ServerDock";
import { defaultNames } from "@/app/factory/builderNames";
import { validateSnapshot } from "@/app/factory/data";
import type { FactoryData, ServerDockSignal } from "@/app/factory/types";

const now = "2026-11-30T18:33:00Z";
const dock: ServerDockSignal = {
  at: "2026-11-30T18:00:21Z",
  turns: [
    { turn: 60, builder: "D", number: 14029, merging_at: "2026-11-30T18:28:10Z" },
    { turn: 61, builder: "S", number: 14028 },
  ],
};

test("the server dock names the release and its next turn from NOW", () => {
  const html = renderToStaticMarkup(<ServerDock dock={dock} names={defaultNames} now={now} />);
  const words = html.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ");
  expect(words).toContain("Atlas is merging #14029");
  expect(words).toContain("Release running for 4 min.");
  expect(words).toContain("After that, Speed with #14028");
  expect(html).toContain('href="https://github.com/alexander-bain/bainluck/pull/14029"');
});

test("the server dock says it is clear after a coordinator line with no turn", () => {
  const html = renderToStaticMarkup(<ServerDock dock={{ ...dock, turns: [] }} names={defaultNames} now={now} />);
  expect(html).toContain("The server dock is clear.");
});

test("an invalid turn signal leaves the rest of the published floor readable", () => {
  const snapshot: FactoryData = {
    schema_version: 1, generated_at: now, observed_since: dock.at,
    changes: [], jams: [], coverage: [],
    signals: { tests: "passing", testflight: "success", server_dock: dock },
  };
  expect(validateSnapshot(snapshot).signals.server_dock).toEqual(dock);
  const invalid = { ...dock, turns: [...dock.turns].reverse() };
  expect(validateSnapshot({ ...snapshot, signals: { ...snapshot.signals, server_dock: invalid } })
    .signals.server_dock).toBeUndefined();
});
